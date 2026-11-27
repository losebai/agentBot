"""为模型 SDK 提供有界传输，认证只来自当前数据库快照。"""

import json
from asyncio import CancelledError, sleep
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, NoReturn

import httpx

from agent_bot.ai.call_records import sanitize_context
from agent_bot.ai.errors import AiError
from agent_bot.ai.providers.parsing import parse_ndjson, parse_sse
from agent_bot.services.llm_timing import record_timing
from agent_bot.services.request_deadline import remaining_timeout

# 只接受固定阶段名；httpcore 的 info 包含地址、请求头和异常正文，不能直接输出。
_HTTP_PHASES = {
    'connection.connect_tcp', 'connection.start_tls',
    'http11.send_request_headers', 'http11.send_request_body',
    'http11.receive_response_headers', 'http11.response_closed',
    'http2.send_connection_init', 'http2.send_request_headers', 'http2.send_request_body',
    'http2.receive_response_headers', 'http2.response_closed',
}


def _http_trace(attempt: int, dispatched: float) -> Callable[[str, dict], Awaitable[None]]:
    """细分连接、上传和响应头等待，复用 HTTP 传输公开追踪钩子，不发额外请求。"""
    pending: dict[str, float] = {}
    first_phase = True

    async def trace(name: str, info: dict) -> None:
        """只记录阶段耗时与异常类型，忽略传输回调中的敏感字段。"""
        nonlocal first_phase
        phase, _, state = name.rpartition('.')
        if phase not in _HTTP_PHASES:
            return
        if state == 'started':
            started = monotonic()
            if first_phase:
                first_phase = False
                # 包含连接分配和调度到首个网络阶段的时间，不把它等同于纯连接池排队。
                record_timing('model_http_dispatch', None, dispatched,
                              status='completed', attempt=attempt)
            pending[phase] = started
        elif state in {'complete', 'failed'}:
            started = pending.pop(phase)
            error = info.get('exception')
            if state == 'complete':
                status = 'completed'
            elif isinstance(error, (CancelledError, GeneratorExit)):
                status = 'cancelled'
            else:
                status = 'failed'
            record_timing('model_http_phase', None, started, status=status, attempt=attempt,
                          operation=phase.split('.', 1)[1],
                          error_type=type(error).__name__ if error is not None else None)

    return trace


def strict_object(text: str | bytes) -> dict:
    """拒绝重复键和非有限数值，防止 SDK 将歧义工具参数悄悄覆盖。"""

    def pairs(items: list[tuple[str, Any]]) -> dict:
        """同一个对象内只允许一个同名属性。"""
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def invalid_constant(value: str) -> NoReturn:
        """JSON 不允许 NaN 或 Infinity。"""
        raise ValueError("non-finite value")

    try:
        value = json.loads(text, object_pairs_hook=pairs, parse_constant=invalid_constant)
        if not isinstance(value, dict):
            raise ValueError("object required")
        return value
    except (ValueError, TypeError, UnicodeError) as error:
        raise AiError("AI_RESPONSE_INVALID") from error


@dataclass
class WireState:
    """每次模型调用独立记录终止状态，不能在并发请求之间共享。"""

    protocol: str
    timeout: float
    credential: str | None
    base_url: str
    user_agent: str = ""
    terminal: bool = False
    finish_reason: str | None = None
    last: dict | None = None
    stream_frames: list[dict] = field(default_factory=list, repr=False)
    response: httpx.Response | None = None
    tool_arguments: dict[int, str] = field(default_factory=dict)
    thinking: str = field(default="", repr=False)
    rejection_reason: str = "unknown"

    def reject(self, reason: str) -> NoReturn:
        """保存代码指定的诊断类别，公开错误码保持稳定，禁止传入上游正文。"""
        self.rejection_reason = reason
        raise AiError("AI_RESPONSE_INVALID")

    def validate_arguments(self, arguments: str) -> None:
        """记录工具参数 JSON 拒绝原因，不记录参数或改变其语义。"""
        try:
            strict_object(arguments)
        except AiError:
            self.reject("invalid_tool_arguments")

    def collect_thinking(self, value: object) -> None:
        """仅保留供应商返回的可见文本，不记录私有延续或加密数据。"""
        if isinstance(value, str):
            self.thinking += value
            if len(self.thinking.encode()) > 1048576:
                raise AiError("AI_RESPONSE_TOO_LARGE")

    def inspect(self, value: dict, *, streaming: bool) -> None:
        """校验协议终态并保留可见思考，正文和工具内容仍由 LangChain 解析。"""
        self.last = value
        if streaming and self.protocol != "openai-responses":
            self.stream_frames.append(value)
        if self.protocol == "ollama":
            if "error" in value:
                raise AiError("AI_UPSTREAM_REJECTED")
            self.collect_thinking(value.get("message", {}).get("thinking"))
            if value.get("done") is True:
                self.terminal = True
                self.finish_reason = value.get("done_reason") or "stop"
        elif self.protocol == "openai-responses":
            kind = value.get("type")
            if kind in {"response.failed", "response.incomplete", "error"}:
                self.reject("upstream_failure_event")
            result = value.get("response", {}) if streaming else value
            if not streaming or kind == "response.completed":
                if result.get("status") != "completed":
                    self.reject("response_not_completed")
                self.terminal = True
                self.finish_reason = "stop"
                self.last = result
        else:
            choices = value.get("choices", [])
            if len(choices) > 1:
                self.reject("multiple_choices")
            if choices:
                if choices[0].get("index", 0) != 0:
                    self.reject("invalid_choice_index")
                if streaming and self.finish_reason:
                    self.reject("choice_after_finish")
                reason = choices[0].get("finish_reason")
                if reason:
                    self.finish_reason = reason
                message = choices[0].get("delta" if streaming else "message", {})
                self.collect_thinking(message.get("reasoning_content"))
                for item in message.get("tool_calls") or []:
                    arguments = item.get("function", {}).get("arguments", "")
                    if streaming:
                        index = item["index"]
                        # 索引只负责关联分片；工具调用额度由执行图的运行配置统一检查。
                        if type(index) is not int or index < 0:
                            self.reject("invalid_tool_index")
                        self.tool_arguments[index] = self.tool_arguments.get(index, "") + arguments
                        if len(self.tool_arguments[index].encode()) > 65536:
                            raise AiError("AI_RESPONSE_TOO_LARGE")
                    else:
                        self.validate_arguments(arguments)
            if not streaming:
                self.terminal = bool(choices and self.finish_reason)
        if not streaming and not self.terminal:
            self.reject("missing_terminal")


    def archive_response(self) -> dict | list[dict] | None:
        """保留上游 JSON；工具参数分片不单独归档，完整参数另有脱敏执行步骤。"""
        if self.stream_frames:
            if self.protocol == "openai-chat":
                for frame in self.stream_frames:
                    for choice in frame.get("choices", []):
                        for call in choice.get("delta", {}).get("tool_calls") or []:
                            if "function" in call:
                                call["function"].pop("arguments", None)
            return sanitize_context(self.stream_frames)
        if self.protocol == "openai-responses":
            return sanitize_context({
                key: value for key, value in self.last.items()
                if key not in {"instructions", "input"}
            })
        return sanitize_context(self.last)


class GuardedStream(httpx.AsyncByteStream):
    """在 SDK 读取之前检查单帧和总字节预算，关闭时归还原响应。"""

    def __init__(self, response: httpx.Response, state: WireState) -> None:
        """一个包装流只对应一个上游响应。"""
        self.response, self.state = response, state
        self.started = monotonic()
        self.status = "cancelled"
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """完整转发并校验终态后结束，不把等待 HTTP EOF 计入已完成的生成。"""
        total = 0

        async def chunks() -> AsyncIterator[bytes]:
            """预算独立于 TCP 分块，避免单个大块绕过限额。"""
            nonlocal total
            async for chunk in self.response.aiter_bytes():
                remaining_timeout(self.state.timeout)
                total += len(chunk)
                if total > 4 * 1048576:
                    raise AiError("AI_RESPONSE_TOO_LARGE")
                yield chunk

        parser = parse_ndjson if self.state.protocol == "ollama" else parse_sse
        try:
            async with aclosing(chunks()) as source, aclosing(parser(source)) as frames:
                async for data in frames:
                    if data == "[DONE]" and self.state.protocol == "openai-chat":
                        if self.state.finish_reason not in {"stop", "tool_calls"}:
                            self.state.reject("invalid_finish_reason")
                        self.state.terminal = True
                        for arguments in self.state.tool_arguments.values():
                            self.state.validate_arguments(arguments)
                    else:
                        try:
                            value = strict_object(data)
                        except AiError:
                            self.state.reject("invalid_event_json")
                        self.state.inspect(value, streaming=True)
                    if self.state.terminal:
                        self.status = "completed"
                        # 终态帧已经在内存中，先归还连接，避免 SDK 在 yield 后停止读取而延迟清理。
                        await self.aclose()
                    # 必须先把终态完整交给 SDK，保留用量、工具参数和 Responses 私有延续。
                    yield (
                        data + "\n" if self.state.protocol == "ollama"
                        else "data: " + data + "\n\n"
                    ).encode()
                    if self.state.terminal:
                        return
            self.state.reject("missing_terminal")
        except (CancelledError, GeneratorExit):
            if not self.state.terminal:
                self.status = "cancelled"
            raise
        except Exception:
            self.status = "failed"
            raise
        finally:
            # 提前结束、取消和协议拒绝都显式关闭原响应，不依赖 SDK 或生成器析构。
            await self.aclose()

    async def aclose(self) -> None:
        """结束或消费者取消时只释放和计时一次，不依赖生成器再次被读取。"""
        if not self.closed:
            self.closed = True
            try:
                await self.response.aclose()
            finally:
                record_timing("model_response_stream", None, self.started, status=self.status)


class ModelTransport(httpx.AsyncBaseTransport):
    """SDK 借用运行时拥有的 HTTP 池，不拥有或关闭公共池。"""

    def __init__(self, http: httpx.AsyncClient, state: WireState) -> None:
        """凭据和协议来自这一次调用的固定快照。"""
        self.http, self.state = http, state
        self.stream: GuardedStream | None = None
        self.started = monotonic()
        self.deadline = self.started + state.timeout

    async def _send(self, request: httpx.Request) -> httpx.Response:
        """细分每次尝试的网络等待；仅在未收到成功响应时沿用总预算重试三次。"""
        for attempt in range(4):
            timeout = remaining_timeout(self.deadline - monotonic())
            request.extensions["timeout"] = httpx.Timeout(timeout).as_dict()
            started, status = monotonic(), "failed"
            request.extensions['trace'] = _http_trace(attempt + 1, started)
            http_status, error_type = None, None
            try:
                response = await self.http.send(request, stream=True)
            except httpx.TransportError as error:
                error_type = type(error).__name__
                if attempt == 3:
                    raise
            except CancelledError:
                status = "cancelled"
                raise
            else:
                http_status = response.status_code
                status = "completed" if 200 <= http_status < 300 else "rejected"
                if ((response.status_code not in {408, 429} and response.status_code < 500)
                        or attempt == 3):
                    return response
                await response.aclose()
            finally:
                record_timing(
                    "model_http_attempt", None, started, status=status, attempt=attempt + 1,
                    http_status=http_status, error_type=error_type,
                )
            delay = min(0.5 * 2**attempt, remaining_timeout(self.deadline - monotonic()))
            started, status = monotonic(), "cancelled"
            try:
                await sleep(delay)
                status = "completed"
            finally:
                record_timing("model_http_backoff", None, started,
                              status=status, attempt=attempt + 1)
        raise AssertionError("model retry budget exhausted")

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """固定协议及认证；仅重试连接或临时HTTP故障，不重放已开始返回内容的响应。"""
        suffix = {
            "openai-chat": "/chat/completions",
            "openai-responses": "/responses",
            "ollama": "/api/chat",
        }[self.state.protocol]
        request.url = httpx.URL(self.state.base_url + suffix)
        # SDK 可从进程环境补入组织和项目；运行配置只以当前数据库快照为准。
        request.headers.pop("openai-organization", None)
        request.headers.pop("openai-project", None)
        if self.state.credential is None:
            request.headers.pop("authorization", None)
        else:
            request.headers["authorization"] = "Bearer " + self.state.credential
        if self.state.user_agent:
            request.headers["user-agent"] = self.state.user_agent
        payload = strict_object(request.content)
        record_timing("model_request_ready", None, self.started, status="completed")
        response = await self._send(request)
        self.state.response = response
        if not 200 <= response.status_code < 300:
            await response.aclose()
            status = response.status_code
            code = (
                "AI_RATE_LIMITED"
                if status == 429
                else "AI_UPSTREAM_AUTH_REJECTED"
                if status in {401, 403}
                else "AI_UPSTREAM_UNAVAILABLE"
                if status >= 500
                else "AI_UPSTREAM_REJECTED"
            )
            raise AiError(code, status_code=429 if status == 429 else 502)
        # aiter_bytes 已解压，流还会重新分帧，不能继续声明原编码和压缩长度。
        headers = response.headers.copy()
        headers.pop("content-encoding", None)
        headers.pop("content-length", None)
        if payload.get("stream"):
            self.stream = GuardedStream(response, self.state)
            return httpx.Response(
                response.status_code,
                headers=headers,
                stream=self.stream,
                request=request,
            )
        content = bytearray()
        try:
            async for chunk in response.aiter_bytes():
                remaining_timeout(self.state.timeout)
                if len(content) + len(chunk) > 1048576:
                    raise AiError("AI_RESPONSE_TOO_LARGE")
                content.extend(chunk)
            self.state.inspect(strict_object(bytes(content)), streaming=False)
            return httpx.Response(
                response.status_code,
                headers=headers,
                content=bytes(content),
                request=request,
            )
        finally:
            await response.aclose()

    async def aclose(self) -> None:
        """显式关闭包装流并完成计时，SDK 提前退出也不依赖生成器析构；保留公共池。"""
        if self.stream is not None:
            await self.stream.aclose()
        elif self.state.response is not None:
            await self.state.response.aclose()


def map_model_error(error: Exception) -> AiError:
    """SDK 包装异常沿 cause 找回项目错误，其他错误仅返回稳定分类。"""
    current = error
    while current is not None:
        if isinstance(current, AiError):
            return current
        if isinstance(current, (httpx.TimeoutException, TimeoutError)):
            return AiError("AI_TIMEOUT", status_code=504)
        if isinstance(current, httpx.RequestError):
            return AiError("AI_UPSTREAM_UNAVAILABLE", status_code=503)
        current = current.__cause__
    return AiError("AI_RESPONSE_INVALID")
