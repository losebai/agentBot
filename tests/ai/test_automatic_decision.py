"""总决策使用离线普通模型，覆盖严格许可、独立提示和归档边界。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.ai.test_service import make_service

from agent_bot.ai.automatic_decision import AutomaticDecisionService, parse_decision
from agent_bot.ai.call_origin import automatic_decision_action, autonomy_scope, command_scope
from agent_bot.ai.call_records import CallRecordStore
from agent_bot.ai.errors import AiError


def config(**values):
    """配置不读取启动文件或任何生产凭据。"""
    return SimpleNamespace(**{
        "chat_auto_decision_enabled": True, "chat_auto_decision_model": "local",
        "chat_auto_speak_llm_prompt": "之前保存的自动回复规则",
        "chat_auto_decision_timeout_seconds": 20,
        **values,
    })


@pytest.mark.parametrize("content", [
    "true", "同意", '```json\n{"allow":true,"reason":"ok"}\n```',
    '{"allow":"false","reason":"ok"}', '{"allow":1,"reason":"ok"}',
    '{"allow":true}', '{"allow":true,"reason":""}',
    '{"allow":false,"allow":true,"reason":"ok"}',
    '{"allow":true,"reason":"ok","tool":"bash"}',
    json.dumps({"allow": True, "reason": "长" * 201}),
])
def test_ambiguous_output_cannot_grant_permission(content):
    """拒绝强制转换、重复键和附带工具指令的许可。"""
    with pytest.raises(AiError, match="AUTO_DECISION_INVALID"):
        parse_decision(content)


async def test_disabled_never_calls_model():
    """关闭保持旧行为，不要求已经保存有效模型。"""
    ordinary = SimpleNamespace(complete=AsyncMock())
    decision = AutomaticDecisionService(ordinary, config(
        chat_auto_decision_enabled=False, chat_auto_decision_model=""))
    assert await decision.allows("auto_reply", context="消息", session_id="s")
    ordinary.complete.assert_not_awaited()


@pytest.mark.parametrize("allowed", [True, False])
@pytest.mark.parametrize("action", ["auto_reply", "auto_speak", "execute_task", "apply_memory"])
async def test_decision_model_and_reason_archived_without_chat_history(
    catalog, ai_params, ai_database, allowed, action,
):
    """发言与任务分别落入正确分类，许可和拒绝均保留原协议输出且不写聊天历史。"""
    requests = []
    is_reply = action in {"auto_reply", "auto_speak"}
    output = ({"choice": "speak" if allowed else "silent"} if is_reply else
              {"allow": allowed, "reason": "已有明确来源"})

    def respond(request):
        """传输替身只接收本机构造的请求。"""
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "model": "exact/model", "done": True,
            "message": {"role": "assistant", "content": json.dumps(output)},
        })

    ordinary = await make_service(catalog, ai_params, ai_database, respond)
    decision = AutomaticDecisionService(ordinary, config())
    try:
        for index in range(2):
            assert await decision.allows(action, context=f"本次资料{index}",
                                         session_id="s", request_id=f"decision-{index}") is allowed
        assert automatic_decision_action.get() is None
        assert all(request["model"] == "exact/model" for request in requests)
        assert [m["role"] for m in requests[0]["messages"]] == ["system", "user"]
        assert ("之前保存的自动回复规则" in requests[0]["messages"][0]["content"]) is is_reply
        assert "本次资料0" not in json.dumps(requests[1], ensure_ascii=False)
        records = CallRecordStore(ai_params, connect=ai_database.connect)
        page = await records.list_calls(
            category="system", system_kind="auto_speak" if is_reply else "command")
        assert len(page.items) == 2
        assert all(row.type == ("auto_speak" if is_reply else "ordinary") for row in page.items)
        assert not (await records.list_calls(
            category="system", system_kind="command" if is_reply else "auto_speak")).items
        detail = await records.get_call(page.items[0].id)
        assert detail.data["call_origin"] == "automatic_decision"
        assert detail.data["decision_action"] == action
        assert json.loads(detail.replay_context) == output
        assert not (await records.list_calls(category="conversation")).items
    finally:
        await ordinary.aclose()


@pytest.mark.parametrize("action", ["auto_reply", "auto_speak", "execute_task", "discover_task",
                                    "summarize_memory", "apply_memory", "self_reflection",
                                    "learn_experience", "evolve_personality"])
async def test_reply_keeps_existing_prompt_without_leaking_into_other_decisions(action):
    """自动回复策略沿用自定义回复和追问规则，其他业务只得到本动作的规则。"""
    requests = []

    async def complete(request, *, validate_content):
        """捕获模型实际输入，不读取部署配置或调用供应商。"""
        requests.append(request)
        validate_content('{"choice":"speak"}' if action in {"auto_reply", "auto_speak"}
                         else '{"allow":true,"reason":"可以执行"}')

    gate = AutomaticDecisionService(SimpleNamespace(complete=complete), config())
    assert await gate.allows(action, context="当前资料", session_id="s")
    prompt = requests[0].messages[0].content
    is_reply = action in {"auto_reply", "auto_speak"}
    assert ("之前保存的自动回复规则" in prompt) is is_reply
    assert ("成员围绕你的回答继续追问" in prompt) is is_reply
    assert ('{"choice":"speak"}' in prompt) is is_reply
    assert ('{"allow":true' in prompt) is not is_reply
    assert requests[0].model == "local"


@pytest.mark.parametrize(("action", "content", "code"), [
    ("auto_reply", '{"allow":true,"reason":"混入任务协议"}', "AUTO_SPEAK_RESPONSE_INVALID"),
    ("auto_speak", '{"allow":true,"reason":"混入任务协议"}', "AUTO_SPEAK_RESPONSE_INVALID"),
    ("execute_task", '{"choice":"speak"}', "AUTO_DECISION_INVALID"),
    ("auto_speak", '{"choice":"speak","allow":true}', "AUTO_SPEAK_RESPONSE_INVALID"),
])
async def test_foreign_decision_protocol_is_rejected(action, content, code):
    """每个动作只接受自身协议，不猜测或兼容另一业务的许可格式。"""
    async def complete(request, *, validate_content):
        """供应商故意返回其他业务格式，验证错误传播到调用方。"""
        validate_content(content)

    gate = AutomaticDecisionService(SimpleNamespace(complete=complete), config())
    with pytest.raises(AiError, match=code):
        await gate.allows(action, context="资料", session_id="same-session")


async def test_concurrent_speech_command_and_autonomy_keep_protocol_and_record_scope(
    catalog, ai_params, ai_database,
):
    """共享模型与会话并发请求时，各调用保留独立协议、分类及父级来源标记。"""
    entered = set()
    release = asyncio.Event()

    async def respond(request):
        """等待两类请求同时进入传输，防止顺序测试掩盖上下文串用。"""
        body = json.loads(request.content)
        payload = json.loads(body["messages"][-1]["content"])
        action = payload["action"]
        entered.add(action)
        if len(entered) == 2:
            release.set()
        await asyncio.wait_for(release.wait(), timeout=5)
        assert automatic_decision_action.get() == action
        output = ({"choice": "silent"} if action == "auto_speak" else
                  {"allow": True, "reason": "已授权的明确任务"})
        return httpx.Response(200, json={"model": "exact/model", "done": True,
            "message": {"role": "assistant", "content": json.dumps(output)}})

    ordinary = await make_service(catalog, ai_params, ai_database, respond)
    gate = AutomaticDecisionService(ordinary, config())

    async def run(action):
        """模拟指令和自主任务父范围，决策退出后来源恢复且不污染另一协程。"""
        async with command_scope() if action == "auto_speak" else autonomy_scope():
            result = await gate.allows(action, context="同一会话资料", session_id="shared")
            assert automatic_decision_action.get() is None
            return result

    try:
        assert await asyncio.gather(run("auto_speak"), run("execute_task")) == [False, True]
        records = CallRecordStore(ai_params, connect=ai_database.connect)
        for kind, action in (("auto_speak", "auto_speak"), ("command", "execute_task")):
            rows = await records.list_calls(category="system", system_kind=kind)
            assert len(rows.items) == 1
            detail = await records.get_call(rows.items[0].id)
            assert detail.data["call_origin"] == "automatic_decision"
            assert detail.data["decision_action"] == action
        assert not (await records.list_calls(category="conversation")).items
    finally:
        await ordinary.aclose()


async def test_invalid_answer_is_archived_as_failure(catalog, ai_params, ai_database):
    """供应商成功但协议不合法时仍记录失败，不向业务返回许可。"""
    def respond(request):
        """返回无法作为布尔值的字符串。"""
        return httpx.Response(200, json={"model": "exact/model", "done": True,
            "message": {"role": "assistant", "content": '{"allow":"yes","reason":"ok"}'}})
    ordinary = await make_service(catalog, ai_params, ai_database, respond)
    try:
        with pytest.raises(AiError, match="AUTO_DECISION_INVALID"):
            await AutomaticDecisionService(ordinary, config()).allows(
                "execute_task", context="目标", session_id="s")
        assert automatic_decision_action.get() is None
        page = await CallRecordStore(ai_params, connect=ai_database.connect).list_calls(
            category="system", system_kind="command", status="failed")
        assert len(page.items) == 1
    finally:
        await ordinary.aclose()


async def test_cancel_resets_decision_scope():
    """取消传播并重置调用来源，后续普通消息不被错误归类。"""
    entered = asyncio.Event()

    async def complete(*args, **kwargs):
        """在模型调用范围内等待取消。"""
        assert automatic_decision_action.get() == "auto_reply"
        entered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(AutomaticDecisionService(
        SimpleNamespace(complete=complete), config()).allows(
            "auto_reply", context="消息", session_id="s"))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert automatic_decision_action.get() is None
