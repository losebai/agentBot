"""离线验证备用响应重试保留原任务，不扩大工具副作用或请求总预算。"""

import asyncio

import pytest

from agent_bot.agent.contracts import ExecutionAuthority, ModelEvent, ModelTurn, ToolCall
from agent_bot.agent.errors import AgentError
from agent_bot.ai.call_origin import failure_explanation_scope
from agent_bot.ai.errors import AiError

from .test_engine import Provider
from .test_service import request, service_for


@pytest.fixture
async def fallback_service(agent_database, agent_params, seeded_model, monkeypatch):
    """在请求快照中登记显式备用，模型与工具始终使用本地替身。"""
    service = service_for(agent_database, agent_params, maximum_tool_calls=2)
    original_snapshot = service.catalog.snapshot

    async def snapshot(value):
        """保留真实目录读取，只为测试快照增加不同身份的备用模型。"""
        current = await original_snapshot(value)
        fallback = current.resolved.model_copy(update={
            "model": current.resolved.model.model_copy(update={
                "id": seeded_model[2].id + 1, "upstream_model": "offline-backup",
            }),
        })
        return current.model_copy(update={"fallback": fallback})

    monkeypatch.setattr(service.catalog, "snapshot", snapshot)
    try:
        yield service
    finally:
        await service.aclose()


@pytest.mark.parametrize("recovered", [True, False])
async def test_fallback_response_retry_preserves_context_without_replaying_tools(
    fallback_service, recovered,
):
    """工具已执行后只重问失败模型轮，保留备用延续、收尾权限和成功回执数。"""
    class ResponseProvider(Provider):
        """主模型和备用先各完成一次工具调用，最后一轮模拟暂时格式错误。"""

        async def stream_turn(self, call):
            """失败草稿不能进入重问上下文，也不能污染重问成功后的最终正文。"""
            self.calls.append(call)
            count = len(self.calls)
            if count == 2:
                raise AiError("AI_RESPONSE_INVALID")
            if count in {1, 3}:
                yield ModelEvent(kind="turn_end", turn=ModelTurn(
                    model=call.resolved.model.upstream_model,
                    calls=(ToolCall(call_id=f"tool-{count}", name="lookup", arguments={}),),
                    continuation=({"private": "primary" if count == 1 else "backup"},),
                ))
                return
            if count == 4 or not recovered:
                yield ModelEvent(kind="text_delta", delta="未通过校验的草稿")
                raise AiError("AI_RESPONSE_INVALID")
            yield ModelEvent(kind="text_delta", delta="根据原任务和两次工具结果完成回答")
            yield ModelEvent(kind="turn_end", turn=ModelTurn(
                model="offline-backup", content="根据原任务和两次工具结果完成回答",
            ))

    provider = ResponseProvider()
    fallback_service.providers["openai-chat"] = provider
    authority = ExecutionAuthority(entry="qq", allowed_tools=("lookup",))
    if recovered:
        result = await fallback_service.complete(request(), authority)
        assert result.content == "根据原任务和两次工具结果完成回答"
        assert result.model == "offline-backup"
    else:
        with pytest.raises(AgentError, match="AI_RESPONSE_INVALID") as caught:
            await fallback_service.complete(request(), authority)
        assert caught.value.completed_tool_calls == 2
    assert len(provider.calls) == 5
    assert fallback_service.tool_runtime.invoked == ["tool-1", "tool-3"]
    first, retry = provider.calls[3:]
    assert first.final_only and retry.final_only and retry.tools == ()
    assert first.messages == retry.messages
    assert [m.tool_result.content for m in retry.messages if m.tool_result] == [
        "tool facts", "tool facts",
    ]
    assert not any(m.continuation for m in provider.calls[2].messages)
    assert any(m.continuation == ({"private": "backup"},) for m in retry.messages)
    assert all("未通过校验的草稿" not in m.text for m in retry.messages)
    run = (await fallback_service.records.list_runs()).items[0]
    steps = (await fallback_service.records.list_steps(run.execution_id, limit=50)).items
    assert [s.turn for s in steps if s.summary == "AGENT_MODEL_RESPONSE_RETRIED"] == [3]
    assert run.status == ("completed" if recovered else "failed")
    assert fallback_service.active == fallback_service.tool_runtime.active == 0


@pytest.mark.parametrize("code", [
    "AI_TIMEOUT", "AI_UPSTREAM_AUTH_REJECTED", "AI_RATE_LIMITED",
    "AGENT_TOOL_UNAUTHORIZED", "AGENT_TOOL_FAILED", "AI_RESPONSE_TOO_LARGE",
])
async def test_fallback_does_not_retry_non_format_errors(fallback_service, code):
    """超时、鉴权、权限、工具和大小限制不属于新增格式重试范围。"""
    class RejectedProvider(Provider):
        """主模型格式错误后，备用返回不能新增重试的明确故障。"""

        async def stream_turn(self, call):
            """通过调用次数验证备用错误不会触发第三次模型请求。"""
            self.calls.append(call)
            raise AiError("AI_RESPONSE_INVALID" if len(self.calls) == 1 else code)
            yield

    provider = RejectedProvider()
    fallback_service.providers["openai-chat"] = provider
    with pytest.raises(AgentError, match=code):
        await fallback_service.complete(request(), ExecutionAuthority(entry="qq"))
    assert len(provider.calls) == 2
    assert fallback_service.tool_runtime.invoked == []


async def test_failure_explanation_does_not_receive_extra_fallback_retry(fallback_service):
    """错误说明只能按原主备表达一次，不能挤占用于原任务恢复的重试额度。"""
    class InvalidProvider(Provider):
        """所有模型都返回格式错误，不能访问付费模型。"""

        async def stream_turn(self, call):
            """持续失败使任何意外增加的模型请求均可被计数。"""
            self.calls.append(call)
            raise AiError("AI_RESPONSE_INVALID")
            yield

    provider = InvalidProvider()
    fallback_service.providers["openai-chat"] = provider
    async with failure_explanation_scope("original"):
        with pytest.raises(AgentError, match="AI_RESPONSE_INVALID"):
            await fallback_service.complete(request(), ExecutionAuthority(entry="qq"))
    assert len(provider.calls) == 2


async def test_expired_original_deadline_prevents_fallback_retry(fallback_service, monkeypatch):
    """备用格式失败时总期限已到，不能重置时限或开启新的模型尝试。"""
    now = [0.0]
    monkeypatch.setattr("agent_bot.services.request_deadline.monotonic", lambda: now[0])

    class ExpiringProvider(Provider):
        """第二次尝试恰好耗尽原请求期限。"""

        async def stream_turn(self, call):
            """只推进预算时钟，避免真实等待几分钟。"""
            self.calls.append(call)
            if len(self.calls) == 2:
                now[0] = 3600.0
            raise AiError("AI_RESPONSE_INVALID")
            yield

    provider = ExpiringProvider()
    fallback_service.providers["openai-chat"] = provider
    with pytest.raises(AgentError, match="AGENT_TIMEOUT"):
        await fallback_service.complete(request(), ExecutionAuthority(entry="qq"))
    assert len(provider.calls) == 2
    assert fallback_service.active == fallback_service.tool_runtime.active == 0


async def test_cancellation_during_fallback_does_not_start_retry(fallback_service):
    """外部取消必须释放模型和工具作用域，不能被格式重试吞掉。"""
    entered = asyncio.Event()

    class BlockingProvider(Provider):
        """备用开始后保持等待，供宿主主动取消。"""

        async def stream_turn(self, call):
            """取消发生在第二次模型调用，不能继续创建第三次调用。"""
            self.calls.append(call)
            if len(self.calls) == 1:
                raise AiError("AI_RESPONSE_INVALID")
            entered.set()
            await asyncio.Event().wait()
            yield

    provider = BlockingProvider()
    fallback_service.providers["openai-chat"] = provider
    task = asyncio.create_task(fallback_service.complete(request(), ExecutionAuthority(entry="qq")))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(provider.calls) == 2
    assert fallback_service.active == fallback_service.tool_runtime.active == 0
