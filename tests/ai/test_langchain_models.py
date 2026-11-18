"""真实 LangChain 客户端通过离线 HTTP 验证项目的协议及配置边界。"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from unittest.mock import AsyncMock

import httpcore
import httpx
import pytest

from agent_bot.ai.call_origin import automatic_decision_scope
from agent_bot.ai.errors import AiError
from agent_bot.models import ChatMessage
from agent_bot.services.llm_timing import timing_scope
from ai.test_providers import ByteStream, call, response, stream_body


@pytest.mark.parametrize('mode', ['complete', 'stream', 'cancel'])
async def test_real_httpcore_trace_separates_header_wait_without_leaking_payload(
    mode, caplog, monkeypatch,
):
    """真实 HTTPX/httpcore 使用内存网络后端，区分上传、响应头等待及取消，不开服务。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    now = [0.0]
    entered, closed = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr('agent_bot.ai.providers.langchain_http.monotonic', lambda: now[0])
    monkeypatch.setattr('agent_bot.services.llm_timing.monotonic', lambda: now[0])
    body = (stream_body('openai-responses') if mode == 'stream' else
            json.dumps(response('openai-responses')).encode())
    content_type = 'text/event-stream' if mode == 'stream' else 'application/json'
    wire = (f'HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\n'
            f'Content-Length: {len(body)}\r\n\r\n').encode() + body

    class Stream(httpcore.AsyncMockStream):
        """用逻辑时钟模拟网关在响应头之前等待 5.2 秒，不实际休眠。"""

        async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            """取消路径停在响应头阶段，确认计时钩子保留取消信息。"""
            now[0] += 5.2
            entered.set()
            if mode == 'cancel':
                await asyncio.Event().wait()
            return await super().read(max_bytes, timeout)

        async def write(self, buffer: bytes, timeout: float | None = None) -> None:
            """上传只推进十毫秒，不能与服务端响应头等待混在一起。"""
            now[0] += 0.01
            await super().write(buffer, timeout)

        async def aclose(self) -> None:
            """退出前关闭内存连接，测试不得遗留在途请求。"""
            closed.set()
            await super().aclose()

    class Backend(httpcore.AsyncMockBackend):
        """复用公开网络后端注入点，保留真正的协议解析和 trace 事件。"""

        async def connect_tcp(self, host: str, port: int, **kwargs) -> Stream:
            """不解析域名或连接供应商，只模拟五十毫秒 TCP 建连。"""
            now[0] += 0.05
            return Stream([wire])

    transport = httpx.AsyncHTTPTransport()
    await transport._pool.aclose()
    transport._pool = httpcore.AsyncConnectionPool(network_backend=Backend([]))
    provider = LangChainProvider('openai-responses', transport=transport)
    try:
        with timing_scope('http-phases'):
            if mode == 'cancel':
                pending = asyncio.create_task(provider.complete(call('openai-responses')))
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                finally:
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
            elif mode == 'stream':
                events = [event async for event in provider.stream(call('openai-responses'))]
                assert any(event.content for event in events)
            else:
                assert (await provider.complete(call('openai-responses'))).content == '你好\n\n世界'
        phases = [entry.llm_timing for entry in caplog.records
                  if hasattr(entry, 'llm_timing')
                  and entry.llm_timing['stage'] == 'model_http_phase']
        assert {item['operation'] for item in phases} >= {
            'connect_tcp', 'start_tls', 'send_request_headers',
            'send_request_body', 'receive_response_headers',
        }
        headers = next(item for item in phases if item['operation'] == 'receive_response_headers')
        assert headers['duration_ms'] == pytest.approx(5200)
        assert headers['status'] == ('cancelled' if mode == 'cancel' else 'completed')
        assert all(item['request_id'] == 'http-phases' and item['attempt'] == 1 for item in phases)
        assert 'offline.invalid' not in caplog.text and 'Content-Length' not in caplog.text
    finally:
        await provider.aclose()
    assert closed.is_set()


async def test_unified_decision_never_inherits_responses_chat_persona():
    """总决策的 instructions 不继承聊天人设，后续普通请求恢复全局指令。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    requests = []

    def handle(request):
        """拦截 SDK 实际序列化的协议正文。"""
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=response("openai-responses"))

    provider = LangChainProvider(
        "openai-responses", transport=httpx.MockTransport(handle), system_prompt="全局聊天设定",
    )
    configured = call("openai-responses")
    try:
        async with automatic_decision_scope("execute_task"):
            await provider.complete(configured.model_copy(update={
                "request": configured.request.model_copy(update={"messages": (
                    ChatMessage(role="system", content="仅判断本轮任务是否获得授权"),
                    ChatMessage(role="user", content="当前问题"),
                )}),
            }))
        await provider.complete(configured.model_copy(update={
            "request": configured.request.model_copy(update={"messages": (
                ChatMessage(role="system", content="正常聊天人设"),
                ChatMessage(role="user", content="当前问题"),
            )}),
        }))
        assert len(requests) == 2
        assert requests[0]["instructions"] == ""
        assert requests[1]["instructions"] == "全局聊天设定"
        assert requests[0]["input"][0]["content"] == "仅判断本轮任务是否获得授权"
        assert requests[1]["input"][0]["content"] == "正常聊天人设"
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-chat", "openai-responses", "ollama"])
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("agent", [False, True])
@pytest.mark.parametrize("system_prompt", ["全局提示词\n保持原值", ""])
async def test_global_prompt_uses_instructions_and_agent_stays_in_input(
    protocol: str, streaming: bool, agent: bool, system_prompt: str,
) -> None:
    """Responses 只将全局设定放进 instructions，其他协议及独立 Agent 消息保持原位。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    payloads = []

    def handle(request: httpx.Request) -> httpx.Response:
        """截获真实 SDK 序列化正文，不连接供应商。"""
        payloads.append(json.loads(request.content))
        if streaming:
            return httpx.Response(200, stream=ByteStream(stream_body(protocol)))
        return httpx.Response(200, json=response(protocol))

    configured = call(protocol)
    messages = (
        *((ChatMessage(role="system", content=system_prompt, global_prompt=True),)
          if system_prompt else ()),
        ChatMessage(role="system", content="独立 Agent 角色与工具规则"),
        ChatMessage(role="user", content="hi"),
    )
    configured = configured.model_copy(update={
        "request": configured.request.model_copy(update={"messages": messages}),
    })
    provider = LangChainProvider(
        protocol, transport=httpx.MockTransport(handle), system_prompt=system_prompt,
    )
    try:
        if agent:
            model_call = provider.agent_call(configured)
            if streaming:
                _ = [event async for event in provider.stream_turn(model_call)]
            else:
                await provider.complete_turn(model_call)
        elif streaming:
            _ = [event async for event in provider.stream(configured)]
        else:
            await provider.complete(configured)
        assert len(payloads) == 1
        payload = payloads[0]
        if protocol == "openai-responses":
            assert payload["instructions"] == system_prompt
            expected = [message for message in messages if not message.global_prompt]
        else:
            assert "instructions" not in payload
            expected = messages
        sent = payload["input" if protocol == "openai-responses" else "messages"]
        assert [(item["role"], item["content"]) for item in sent] == [
            (message.role, message.content) for message in expected
        ]
        if system_prompt:
            assert json.dumps(payload, ensure_ascii=False).count(
                json.dumps(system_prompt, ensure_ascii=False)
            ) == 1
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-chat", "openai-responses", "ollama"])
async def test_protocol_and_empty_credentials_are_explicit(protocol, monkeypatch):
    """数据库空凭据不能被 SDK 的环境密钥覆盖，路径必须保留自定义前缀。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    monkeypatch.setenv("OPENAI_API_KEY", "environment-key-must-not-be-used")
    monkeypatch.setenv("OLLAMA_API_KEY", "environment-key-must-not-be-used")
    monkeypatch.setenv("OPENAI_ORG_ID", "environment-org")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "environment-project")
    requests = []

    def handle(request):
        """只记录发往离线供应商的实际请求。"""
        requests.append(request)
        return httpx.Response(200, json=response(protocol))

    provider = LangChainProvider(protocol, transport=httpx.MockTransport(handle))
    try:
        result = await provider.complete(call(protocol))
        assert result.content == "你好\n\n世界"
        assert len(requests) == 1
        assert "authorization" not in requests[0].headers
        assert "openai-organization" not in requests[0].headers
        assert "openai-project" not in requests[0].headers
        assert json.loads(requests[0].content)["model"] == "Qwen/X"
        expected = {
            "openai-chat": "/v1/chat/completions",
            "openai-responses": "/v1/responses",
            "ollama": "/v1/api/chat",
        }
        assert requests[0].url.path == expected[protocol]
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-chat", "openai-responses", "ollama"])
async def test_custom_user_agent_overrides_sdk_header(protocol):
    """供应商快照的 User-Agent 必须覆盖各 SDK 自带值。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    seen = []

    def handle(request):
        """记录最终越过受控传输边界的请求头。"""
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, json=response(protocol))

    configured = call(protocol)
    configured = configured.model_copy(update={
        "resolved": configured.resolved.model_copy(update={
            "provider": configured.resolved.provider.model_copy(
                update={"user_agent": "AgentBot-Custom/1.0"}
            )
        })
    })
    provider = LangChainProvider(protocol, transport=httpx.MockTransport(handle))
    try:
        await provider.complete(configured)
        assert seen == ["AgentBot-Custom/1.0"]
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-chat", "openai-responses", "ollama"])
async def test_upstream_failure_retries_three_times_then_raises(
    protocol: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同一模型请求首次失败后最多重试三次，仍失败只返回脱敏错误。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    monkeypatch.setattr("agent_bot.ai.providers.langchain_http.sleep", AsyncMock(), raising=False)
    requests = []

    def handle(request):
        """模拟限流，检查重试结束后没有额外框架重试。"""
        requests.append(request)
        return httpx.Response(429, text="private upstream secret")

    provider = LangChainProvider(protocol, transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(AiError) as error:
            await provider.complete(call(protocol))
        assert error.value.code == "AI_RATE_LIMITED"
        assert "private" not in str(error.value)
        assert len(requests) == 4
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-chat", "openai-responses", "ollama"])
async def test_langchain_stream_closes_on_consumer_disconnect(protocol, caplog):
    """消费者提前停止时关闭供应商流，计时应记为取消而非上游故障。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    raw = ByteStream(stream_body(protocol))
    provider = LangChainProvider(
        protocol, transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=raw))
    )
    try:
        async with aclosing(provider.stream(call(protocol))) as events:
            assert (await anext(events)).content == "你"
        assert raw.closed
        streams = [record.llm_timing for record in caplog.records
                   if hasattr(record, "llm_timing")
                   and record.llm_timing["stage"] == "model_response_stream"]
        assert len(streams) == 1 and streams[0]["status"] == "cancelled"
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-chat", "openai-responses", "ollama"])
@pytest.mark.parametrize("streaming", [False, True])
async def test_model_succeeds_on_last_retry_without_changing_payload(
    protocol: str, streaming: bool, monkeypatch: pytest.MonkeyPatch, caplog,
) -> None:
    """重试恢复沿用同一快照，失败次数与退避可关联执行标识且不泄露正文。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    monkeypatch.setattr("agent_bot.ai.providers.langchain_http.sleep", AsyncMock())
    payloads: list[bytes] = []

    def handle(request: httpx.Request) -> httpx.Response:
        """只模拟供应商前三次暂时不可用，第四次返回完整有效响应。"""
        payloads.append(request.content)
        if len(payloads) < 4:
            return httpx.Response(503, text="private upstream detail")
        if streaming:
            return httpx.Response(200, stream=ByteStream(stream_body(protocol)))
        return httpx.Response(200, json=response(protocol))

    provider = LangChainProvider(protocol, transport=httpx.MockTransport(handle))
    try:
        with timing_scope("retry-execution"):
            if streaming:
                events = [event async for event in provider.stream(call(protocol))]
                assert any(event.content for event in events)
            else:
                assert (await provider.complete(call(protocol))).content == "你好\n\n世界"
        assert len(payloads) == 4 and all(payload == payloads[0] for payload in payloads)
        timings = [record.llm_timing for record in caplog.records
                   if hasattr(record, "llm_timing")]
        attempts = [item for item in timings if item["stage"] == "model_http_attempt"]
        backoffs = [item for item in timings if item["stage"] == "model_http_backoff"]
        assert [item["attempt"] for item in attempts] == [1, 2, 3, 4]
        assert [item["http_status"] for item in attempts] == [503, 503, 503, 200]
        assert [item["status"] for item in attempts] == ["rejected"] * 3 + ["completed"]
        assert [item["attempt"] for item in backoffs] == [1, 2, 3]
        assert all(item["request_id"] == "retry-execution" for item in timings)
        assert "private upstream detail" not in caplog.text
    finally:
        await provider.aclose()


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_model_permanent_rejection_does_not_retry(status: int) -> None:
    """参数或凭据被明确拒绝时不能通过重复请求增加调用量。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        """记录真实HTTP次数，不替换模型调用逻辑。"""
        requests.append(request)
        return httpx.Response(status, text="private credential detail")

    provider = LangChainProvider("openai-chat", transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(AiError):
            await provider.complete(call("openai-chat"))
        assert len(requests) == 1
    finally:
        await provider.aclose()


async def test_model_connection_failure_uses_same_retry_budget(
    monkeypatch: pytest.MonkeyPatch, caplog,
) -> None:
    """连接尚未建立时也允许三次重试，不能交给SDK另起一轮重试。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    monkeypatch.setattr("agent_bot.ai.providers.langchain_http.sleep", AsyncMock())
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        """模拟前三次连接失败、第四次恢复。"""
        requests.append(request)
        if len(requests) < 4:
            raise httpx.ConnectError("private host", request=request)
        return httpx.Response(200, json=response("openai-chat"))

    provider = LangChainProvider("openai-chat", transport=httpx.MockTransport(handle))
    try:
        assert (await provider.complete(call("openai-chat"))).content == "你好\n\n世界"
        assert len(requests) == 4
        attempts = [record.llm_timing for record in caplog.records
                    if hasattr(record, "llm_timing")
                    and record.llm_timing["stage"] == "model_http_attempt"]
        assert [item.get("error_type") for item in attempts] == ["ConnectError"] * 3 + [None]
        assert "private host" not in caplog.text
    finally:
        await provider.aclose()


async def test_model_retries_stop_when_total_deadline_is_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """首次请求耗尽总预算时不能等待或重试，重试不能重置单次模型的截止时间。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    now = [0.0]
    requests: list[httpx.Request] = []
    monkeypatch.setattr("agent_bot.ai.providers.langchain_http.monotonic", lambda: now[0])

    def handle(request: httpx.Request) -> httpx.Response:
        """用单调时钟模拟请求已消耗全部预算，不实际等待。"""
        requests.append(request)
        now[0] = 1.0
        return httpx.Response(503)

    provider = LangChainProvider("openai-chat", transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(AiError) as caught:
            request = call("openai-chat")
            await provider.complete(request.model_copy(update={
                "request": request.request.model_copy(update={"timeout_seconds": 0.1}),
            }))
        assert caught.value.code == "AI_TIMEOUT" and len(requests) == 1
    finally:
        await provider.aclose()


async def test_cancelling_model_backoff_stops_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """重试退避期间取消后立即归还资源，后台不能继续发起请求。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    entered = asyncio.Event()
    responses: list[httpx.Response] = []

    async def pause(seconds: float) -> None:
        """只替换退避时钟，保持真实模型SDK与HTTP请求。"""
        entered.set()
        await asyncio.Event().wait()

    def handle(request: httpx.Request) -> httpx.Response:
        """返回必须关闭后才进入退避的临时错误响应。"""
        result = httpx.Response(503)
        responses.append(result)
        return result

    monkeypatch.setattr("agent_bot.ai.providers.langchain_http.sleep", pause)
    provider = LangChainProvider("openai-chat", transport=httpx.MockTransport(handle))
    task = asyncio.create_task(provider.complete(call("openai-chat")))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(responses) == 1 and responses[0].is_closed
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await provider.aclose()


async def test_model_stream_failure_after_text_does_not_repeat_request(caplog) -> None:
    """正文后断流只记录失败，不能重放请求而重复正文或产生另一批工具调用。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    class InterruptedStream(httpx.AsyncByteStream):
        """供应商返回一个有效文本片段后断开连接。"""

        async def __aiter__(self) -> AsyncIterator[bytes]:
            """仅替换网络读取边界，保留SDK和协议聚合。"""
            data = {"id": "reply", "model": "Qwen/X", "choices": [
                {"index": 0, "delta": {"role": "assistant", "content": "部分正文"}},
            ]}
            yield ("data: " + json.dumps(data) + "\n\n").encode()
            raise httpx.ReadError("private connection detail")

    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        """记录实际模型请求次数，成功响应后的断流不属于HTTP重试范围。"""
        requests.append(request)
        return httpx.Response(200, stream=InterruptedStream())

    provider = LangChainProvider("openai-chat", transport=httpx.MockTransport(handle))
    received: list[str] = []
    try:
        with pytest.raises(AiError):
            async for event in provider.stream(call("openai-chat")):
                received.append(event.content)
        assert "".join(received) == "部分正文" and len(requests) == 1
        streams = [record.llm_timing for record in caplog.records
                   if hasattr(record, "llm_timing")
                   and record.llm_timing["stage"] == "model_response_stream"]
        assert len(streams) == 1 and streams[0]["status"] == "failed"
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-responses", "openai-chat", "ollama"])
async def test_terminal_frame_finishes_without_waiting_for_http_eof(protocol: str, caplog) -> None:
    """终态已包含结果和用量，HTTP 尾部不关闭不能拖慢请求或变成模型超时。"""
    from agent_bot.ai.providers.langchain import LangChainProvider

    class OpenTailStream(httpx.AsyncByteStream):
        """提供真实协议终态，之后保持连接以检测多余的读取。"""

        tail_read = False
        closed = False

        async def __aiter__(self) -> AsyncIterator[bytes]:
            """NDJSON 显式换行，避免把未分帧内容误当作已完成的终态。"""
            yield stream_body(protocol) + (b"\n" if protocol == "ollama" else b"")
            self.tail_read = True
            await asyncio.Event().wait()

        async def aclose(self) -> None:
            """验证提前结束时确实归还原始响应。"""
            self.closed = True

    body = OpenTailStream()
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        """所有协议只允许发起一次内存请求。"""
        requests.append(request)
        return httpx.Response(200, stream=body)

    provider = LangChainProvider(protocol, transport=httpx.MockTransport(handle))

    async def consume():
        """真实 SDK 应交付完整结果，不需要释放模拟的 HTTP 尾部。"""
        with timing_scope("terminal-execution"):
            return [event async for event in provider.stream(call(protocol))]

    try:
        events = await asyncio.wait_for(consume(), timeout=2)
        assert events[-1].kind == "done"
        assert "".join(event.content for event in events if event.kind == "content") == "你好"
        assert not body.tail_read and body.closed and len(requests) == 1
        streams = [record.llm_timing for record in caplog.records
                   if hasattr(record, "llm_timing")
                   and record.llm_timing["stage"] == "model_response_stream"]
        assert len(streams) == 1
        assert streams[0]["request_id"] == "terminal-execution"
        assert streams[0]["status"] == "completed"
    finally:
        await provider.aclose()
