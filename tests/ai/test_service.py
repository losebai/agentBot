"""离线验证普通模型服务的归档、计时、超时与取消边界。"""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from agent_bot.ai.contracts import ModelCreate, ProviderCreate, TextRequest
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.ai.errors import AiError
from agent_bot.ai.providers.ollama import OllamaProvider
from agent_bot.ai.providers.transport import ProviderTransport
from agent_bot.ai.service import AiService
from agent_bot.ai.sessions import AiSessionStore
from agent_bot.models import ChatMessage
from agent_bot.services.request_deadline import remaining_timeout, request_deadline

from .test_providers import ByteStream, stream_body


async def make_service(catalog, ai_params, ai_database, handler):
    provider = await catalog.create_provider(
        ProviderCreate(
            name="local", protocol="ollama", base_url="https://offline.invalid", enabled=True
        )
    )
    await catalog.create_model(
        ModelCreate(
            alias="local", upstream_model="exact/model", provider_id=provider.id, enabled=True
        )
    )
    return AiService(
        catalog,
        AiSessionStore(ai_params, connect=ai_database.connect),
        CredentialResolver(),
        {"ollama": OllamaProvider(ProviderTransport(httpx.MockTransport(handler)))},
    )


def request(timeout=2):
    return TextRequest(
        model="local", session_id="s", request_id="r", prompt="hello", timeout_seconds=timeout
    )


async def test_complete_records_without_losing_result(catalog, ai_params, ai_database, caplog):
    """归档失败保留结果，传输日志与实际执行记录使用同一标识。"""
    service = await make_service(
        catalog,
        ai_params,
        ai_database,
        lambda req: httpx.Response(
            200, json={"model": "exact/model",
                       "message": {"role": "assistant", "content": "已生成的回复"}, "done": True}
        ),
    )
    try:
        result = await service.complete(request())
        assert result.content == "已生成的回复" and result.record_saved
        assert (await service.sessions.get_record(result.execution_id)).content == result.content
        timings = [record.llm_timing for record in caplog.records
                   if hasattr(record, "llm_timing")]
        assert timings and all(item["request_id"] == result.execution_id for item in timings)
        service.sessions.save = AsyncMock(side_effect=RuntimeError("private upstream input"))
        second = await service.complete(request())
        assert second.content == "已生成的回复" and not second.record_saved
        assert second.execution_id in caplog.text
        assert "private upstream input" not in caplog.text
    finally:
        await service.aclose()


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("maximum", [120_000, 300_000])
async def test_plain_context_budget_is_checked_before_upstream_call(
    catalog, ai_params, ai_database, streaming, maximum,
):
    """普通及流式入口按运行预算校验总量，大于旧限制的合法请求可以正常发送。"""
    sent = []

    def handle(req):
        """只记录离线请求；额度不足时不应进入传输层。"""
        sent.append(req)
        if streaming:
            return httpx.Response(200, stream=ByteStream(stream_body("ollama")))
        return httpx.Response(200, json={"model": "exact/model", "message": {
            "role": "assistant", "content": "已生成回复",
        }, "done": True})

    service = await make_service(catalog, ai_params, ai_database, handle)
    service.maximum_context_chars = maximum
    incoming = TextRequest(
        model="local", session_id="s", request_id="r", prompt="继续", messages=tuple(
            ChatMessage(role="user", content="资料" * 15_000) for _ in range(5)
        ),
    )
    try:
        if streaming:
            events = [e async for e in service.stream(incoming)]
            if maximum == 120_000:
                assert events[-1].code == "AI_CONTEXT_TOO_LARGE"
            else:
                assert events[-1].kind == "done"
        elif maximum == 120_000:
            with pytest.raises(AiError, match="AI_CONTEXT_TOO_LARGE"):
                await service.complete(incoming)
        else:
            assert (await service.complete(incoming)).content == "已生成回复"
        assert len(sent) == (0 if maximum == 120_000 else 1)
        assert service.active_requests == 0
    finally:
        await service.aclose()


@pytest.mark.parametrize("operation", ["complete", "discovery"])
async def test_active_conversations_exclude_discovery_and_release_on_cancel(
    catalog, ai_params, ai_database, operation,
):
    """真实请求挂起时观察活动计数，模型发现不计为对话，取消后必须归还。"""
    entered = asyncio.Event()

    async def pause(req):
        """停在隔离传输中等待取消，不发送任何外部请求。"""
        entered.set()
        await asyncio.Event().wait()

    service = await make_service(catalog, ai_params, ai_database, pause)
    pending = asyncio.create_task(service.complete(request()) if operation == "complete" else
                                  service.upstream_models(1, 1))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert service.active_requests == (1 if operation == "complete" else 0)
    finally:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert service.active_requests == 0
        if operation == "complete":
            records = await service.sessions.list_records(session_id="s", status="cancelled")
            assert len(records.items) == 1
        await service.aclose()


@pytest.mark.parametrize("streaming", [False, True])
async def test_deadline_is_total_and_nested_budget_shrinks(
    catalog, ai_params, ai_database, streaming, caplog, monkeypatch,
):
    """父预算耗尽后仍记录失败及传输取消，不延长模型预算或再次发送请求。"""
    sent = []
    clock = [100.0]
    monkeypatch.setattr("agent_bot.services.request_deadline.monotonic", lambda: clock[0])

    async def slow(req):
        """停在第一次 HTTP 尝试，模拟网关响应头迟迟未返回。"""
        sent.append(req)
        try:
            await asyncio.Event().wait()
        finally:
            # 显式耗尽逻辑时钟，避免 Windows 定时器提前唤醒影响预算断言。
            clock[0] += 3

    service = await make_service(catalog, ai_params, ai_database, slow)
    try:
        with request_deadline(0.05):
            if streaming:
                events = [event async for event in service.stream(request())]
                assert events[-1].kind == "error" and events[-1].code == "AI_TIMEOUT"
            else:
                with pytest.raises(AiError, match="AI_TIMEOUT"):
                    await service.complete(request())
            with pytest.raises(TimeoutError):
                remaining_timeout(2)
        records = await service.sessions.list_records(session_id="s", status="failed")
        assert len(records.items) == 1
        record = await service.sessions.get_record(records.items[0].execution_id)
        assert record.error_code == "AI_TIMEOUT" and record.request_id == "r"
        assert record.model == "exact/model"
        attempts = [entry.llm_timing for entry in caplog.records
                    if hasattr(entry, "llm_timing")
                    and entry.llm_timing["stage"] == "model_http_attempt"]
        assert len(sent) == len(attempts) == 1
        assert attempts[0]["request_id"] == record.execution_id
        assert attempts[0]["attempt"] == 1 and attempts[0]["status"] == "cancelled"
        assert "http_status" not in attempts[0]
        assert service.active_requests == 0
    finally:
        await service.aclose()


async def test_archive_timeout_preserves_result_and_releases_save(
    catalog, ai_params, ai_database, caplog,
):
    """独立归档仍有上限，取消保存后返回已有结果且不重试模型或记录。"""
    stopped = asyncio.Event()

    async def stalled_save(record):
        """模拟不可用的归档端，确认返回前已完成取消而非遗留保存任务。"""
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    service = await make_service(
        catalog, ai_params, ai_database,
        lambda req: httpx.Response(200, json={"model": "exact/model", "message": {
            "role": "assistant", "content": "已生成的回复",
        }, "done": True}),
    )
    service.sessions.save = AsyncMock(side_effect=stalled_save)
    try:
        result = await asyncio.wait_for(service.complete(request(timeout=0.1)), 2)
        assert result.content == "已生成的回复" and not result.record_saved
        assert stopped.is_set() and service.active_requests == 0
        service.sessions.save.assert_awaited_once()
        timings = [entry.llm_timing for entry in caplog.records
                   if hasattr(entry, "llm_timing") and entry.llm_timing["stage"] == "ai_record"]
        assert len(timings) == 1 and timings[0]["status"] == "failed"
        assert timings[0]["error_type"] == "TimeoutError"
        assert timings[0]["request_id"] == result.execution_id
    finally:
        await service.aclose()


async def test_stream_terminal_and_saved_content(catalog, ai_params, ai_database, caplog):
    """流终态归档完整正文，跨逐块任务的传输计时仍关联同一执行标识。"""
    service = await make_service(
        catalog,
        ai_params,
        ai_database,
        lambda req: httpx.Response(200, stream=ByteStream(stream_body("ollama"))),
    )
    try:
        events = [event async for event in service.stream(request())]
        assert [event.kind for event in events] == ["start", "delta", "delta", "done"]
        record = await service.sessions.get_record(events[-1].metadata.execution_id)
        assert record.content == "你好" and record.status == "completed"
        timings = [entry.llm_timing for entry in caplog.records if hasattr(entry, "llm_timing")]
        assert timings and all(item["request_id"] == record.execution_id for item in timings)
    finally:
        await service.aclose()


@pytest.mark.parametrize("expired", [False, True])
async def test_close_stream_records_cancelled(
    catalog, ai_params, ai_database, monkeypatch, expired,
):
    """流关闭时保存已有正文；已耗尽的模型预算也不能阻止取消归档与连接释放。"""
    clock = [100.0]
    monkeypatch.setattr("agent_bot.services.request_deadline.monotonic", lambda: clock[0])
    stream = ByteStream(stream_body("ollama"))
    service = await make_service(
        catalog, ai_params, ai_database, lambda req: httpx.Response(200, stream=stream)
    )
    generator = service.stream(request())
    try:
        assert (await anext(generator)).kind == "start"
        assert (await anext(generator)).delta == "你"
        if expired:
            clock[0] += 3
        await generator.aclose()
        records = await service.sessions.list_records(session_id="s", status="cancelled")
        assert len(records.items) == 1
        assert (await service.sessions.get_record(records.items[0].execution_id)).content == "你"
        assert stream.closed
    finally:
        await generator.aclose()
        await service.aclose()
