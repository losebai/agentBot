"""验证 DSH Bridge 的只读操作、审计和调用链边界。"""

from datetime import datetime, timedelta, timezone

import pytest

from agent_bot.dsh.audit import DshAudit
from agent_bot.dsh.bridge import DshGateway, new_context
from agent_bot.dsh.contracts import DshCallContext, DshCallRequest, DshCallResponse
from agent_bot.dsh.loop_guard import DshCallLimitError, DshLoopGuard


class FakeBridge:
    """离线桥接替身，记录已通过网关的请求。"""

    def __init__(self):
        self.calls = []

    async def call(self, request):
        self.calls.append(request)
        return DshCallResponse(
            request_id=request.context.request_id, status="completed", result={"ok": True},
        )


def make_request(operation="tree", *, depth=0, deadline=None):
    """构造带未来截止时间的调用。"""
    context = new_context("request_123456789", "agentbot", "qq_session").model_copy(update={
        "depth": depth,
        "deadline": deadline or datetime.now(timezone.utc) + timedelta(seconds=30),
    })
    return DshCallRequest(context=context, operation=operation)


@pytest.mark.asyncio
async def test_gateway_forwards_read_and_records_audit():
    """允许的读取请求到达桥接并产生脱敏元数据审计。"""
    bridge, records = FakeBridge(), []
    result = await DshGateway(bridge, audit=DshAudit(records.append)).call(make_request())
    assert result.status == "completed" and len(bridge.calls) == 1
    assert records[0]["operation"] == "tree" and "query" not in records[0]


@pytest.mark.asyncio
async def test_gateway_rejects_depth_before_bridge():
    """递归过深时不触发 DSH。"""
    bridge = FakeBridge()
    with pytest.raises(DshCallLimitError) as error:
        await DshGateway(bridge).call(make_request(depth=3))
    assert error.value.code == "DSH_CALL_DEPTH" and bridge.calls == []


def test_dsh_forward_without_parent_is_rejected():
    """DSH 反向进入 bot 时必须能关联到父调用。"""
    context = DshCallContext(
        request_id="request_123456789", caller="dsh", workspace_id="agentbot",
        deadline=datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    with pytest.raises(DshCallLimitError) as error:
        DshLoopGuard().validate(context)
    assert error.value.code == "DSH_CALL_PARENT"


def test_new_context_has_future_deadline():
    """第一层 bot 请求带有有限截止时间。"""
    context = new_context("request_123456789", "agentbot")
    assert context.deadline > datetime.now(timezone.utc)
