"""普通模型调用共享并发预算、取消和归档边界，并暴露当前对话活动计数。"""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import aclosing, asynccontextmanager
from datetime import datetime, timezone

import anyio

from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.context import DEFAULT_CONTEXT_MAX_CHARS
from agent_bot.ai.contracts import (
    AiCompletion,
    AiEvent,
    CatalogReadiness,
    ProviderCall,
    ProviderProtocol,
    ProviderResult,
    SessionWrite,
    TextRequest,
    TokenUsage,
)
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.ai.errors import AiError
from agent_bot.ai.model_discovery import discover_models
from agent_bot.ai.providers.base import TextProvider, require_text
from agent_bot.ai.sessions import AiSessionStore
from agent_bot.services.llm_timing import record_timing, timing_scope
from agent_bot.services.request_deadline import (
    clear_request_deadline,
    remaining_timeout,
    request_deadline,
)

logger = logging.getLogger(__name__)


class AiService:
    """普通模型调用共用并发名额，独立统计对话活动并保留取消和归档边界。"""

    def __init__(
        self,
        catalog: AiCatalog,
        sessions: AiSessionStore,
        credentials: CredentialResolver,
        providers: Mapping[ProviderProtocol, TextProvider],
        *,
        max_concurrent_requests: int = 8,
        maximum_context_chars: int = DEFAULT_CONTEXT_MAX_CHARS,
    ):
        """注入目录、协议供应商及服务端上下文预算，模型发现与生成共用并发限制。"""
        self.catalog, self.sessions, self.credentials = catalog, sessions, credentials
        self.providers = providers
        self._maximum = max_concurrent_requests
        if maximum_context_chars <= 0:
            raise ValueError("context character limit must be positive")
        self.maximum_context_chars = maximum_context_chars
        self._active = 0
        self._active_requests = 0
        self._closed = False

    @property
    def active_requests(self) -> int:
        """当前普通对话请求数，不将模型目录发现请求算作正在生成的对话。"""
        return self._active_requests

    def credential_available(self, provider) -> bool:
        """供应商就绪状态只检查数据库快照中的凭据。"""
        return self.credentials.is_available(provider)

    async def upstream_models(self, provider_id, expected_revision):
        """模型发现与生成共用活动配额和协议传输，退出时归还名额。"""
        async with self._slot(conversation=False):
            with request_deadline(15):
                provider = await self.catalog.get_provider(provider_id, expected_revision)
                result = await discover_models(
                    provider, self.providers[provider.protocol].transport
                )
                # 拉取期间配置发生变化时拒绝旧结果，前端重新刷新后才能导入。
                await self.catalog.get_provider(provider_id, expected_revision)
                return result

    async def readiness(self, model: str | None = None) -> CatalogReadiness:
        result = await self.catalog.readiness(model)
        if result.code or model is None:
            return result
        resolved = await self.catalog.resolve(model)
        available = self.credential_available(resolved.provider)
        return result.model_copy(
            update={
                "credential_available": available,
                "code": None if available else "AI_CREDENTIAL_MISSING",
            }
        )

    @asynccontextmanager
    async def _slot(self, *, conversation: bool = True):
        """在同一事件循环内占用名额，所有终态和取消都归还活动计数。"""
        if self._closed or self._active >= self._maximum:
            raise AiError("AI_BUSY", status_code=429)
        self._active += 1
        if conversation:
            self._active_requests += 1
        try:
            yield
        finally:
            self._active -= 1
            if conversation:
                self._active_requests -= 1

    async def _prepare(self, request: TextRequest):
        """先检查运行快照中的总上下文预算，再固定本次模型、地址和凭据。"""
        if sum(len(message.content) for message in request.messages) > self.maximum_context_chars:
            raise AiError("AI_CONTEXT_TOO_LARGE", status_code=422)
        resolved = await self.catalog.resolve(request.model)
        if request.image_data is not None and not resolved.model.media.vision_enabled:
            raise AiError("MEDIA_VISION_UNSUPPORTED", status_code=422)
        provider = self.providers.get(resolved.provider.protocol)
        if provider is None:
            raise AiError("AI_PROTOCOL_UNSUPPORTED", status_code=422)
        provider.validate_options(request.options)
        credential = self.credentials.resolve(resolved.provider)
        return provider, ProviderCall(request=request, resolved=resolved, credential=credential)

    async def _record(
        self,
        request: TextRequest,
        execution_id: str,
        started: float,
        *,
        status: str,
        content: str,
        model: str,
        stats: TokenUsage,
        error_code: str | None = None,
        llm_response: dict | list[dict] | None = None,
    ) -> bool:
        """用独立预算归档终态及已收到的上游响应，不重放失败调用。"""
        record = SessionWrite(
            execution_id=execution_id,
            session_id=request.session_id,
            request_id=request.request_id,
            configured_model=request.model,
            model=model,
            status=status,
            duration_ms=max(0, int((time.monotonic() - started) * 1000)),
            usage=stats,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            error_code=error_code,
            prompt=request.prompt,
            content=content,
            llm_response=llm_response,
            request_context={
                'model': request.model,
                'messages': [message.model_dump() for message in request.messages],
                'options': request.options.model_dump(exclude_none=True),
            },
        )
        record_started, record_status = time.monotonic(), "failed"
        error_type = None
        try:
            # 这里只解除模型预算；归档仍限时并在返回前等待释放，不重试或派生后台保存。
            with anyio.CancelScope(shield=True), clear_request_deadline():
                await asyncio.wait_for(self.sessions.save(record), min(request.timeout_seconds, 10))
            record_status = "completed"
            return True
        except asyncio.CancelledError:
            record_status = "cancelled"
            raise
        except Exception as error:
            error_type = type(error).__name__
            logger.warning(
                "AI record unavailable: execution_id=%s request_id=%s status=%s error_type=%s",
                execution_id, request.request_id, status, error_type,
            )
            return False
        finally:
            record_timing("ai_record", execution_id, record_started, status=record_status,
                          operation=status, error_type=error_type)

    async def complete(
        self, request: TextRequest, *, validate_content: Callable[[str], object] | None = None,
    ) -> AiCompletion:
        """执行普通文本调用；有固定输出契约时在成功归档前验证，不重试模型。"""
        started, execution_id = time.monotonic(), uuid.uuid4().hex
        async with self._slot():
            with request_deadline(request.timeout_seconds), timing_scope(execution_id):
                result: ProviderResult | None = None
                model = request.model
                try:

                    async def invoke():
                        """在上游返回前保留本次实际请求的模型，供失败归档使用。"""
                        nonlocal model
                        provider, call = await self._prepare(request)
                        model = call.resolved.model.upstream_model
                        result = await provider.complete(call)
                        require_text(result.content)
                        return result

                    timeout = remaining_timeout(request.timeout_seconds)
                    result = await asyncio.wait_for(invoke(), timeout)
                    if validate_content is not None:
                        validate_content(result.content)
                except asyncio.CancelledError:
                    await self._record(
                        request,
                        execution_id,
                        started,
                        status="cancelled",
                        content="",
                        model=model,
                        stats=TokenUsage(),
                    )
                    raise
                except Exception as original:
                    error = (
                        original
                        if isinstance(original, AiError)
                        else AiError(
                            "AI_TIMEOUT"
                            if isinstance(original, TimeoutError)
                            else "AI_RESPONSE_INVALID",
                            status_code=504 if isinstance(original, TimeoutError) else 502,
                        )
                    )
                    await self._record(
                        request,
                        execution_id,
                        started,
                        status="failed",
                        # 协议校验失败时模型已经产生用量，不能丢失实际响应元数据。
                        content=result.content if result is not None else "",
                        model=result.model if result is not None else model,
                        stats=result.usage if result is not None else TokenUsage(),
                        error_code=error.code,
                        llm_response=result.llm_response if result is not None else None,
                    )
                    raise error from original
                saved = await self._record(
                    request,
                    execution_id,
                    started,
                    status="completed",
                    content=result.content,
                    model=result.model,
                    stats=result.usage,
                    llm_response=result.llm_response,
                )
                return AiCompletion(
                    **result.model_dump(),
                    execution_id=execution_id,
                    request_id=request.request_id,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    record_saved=saved,
                )

    async def stream(self, request: TextRequest):
        """逐块交付文本并关联传输计时，取消和终态仍保留独立归档边界。"""
        started, execution_id = time.monotonic(), uuid.uuid4().hex
        parts, size, terminal = [], 0, False
        model, stats = request.model, TokenUsage()
        try:
            async with self._slot():
                with request_deadline(request.timeout_seconds), timing_scope(execution_id):
                    try:
                        timeout = remaining_timeout(request.timeout_seconds)
                        provider, call = await asyncio.wait_for(self._prepare(request), timeout)
                        model = call.resolved.model.upstream_model
                        yield AiEvent(kind="start", request_id=request.request_id)
                        async with aclosing(provider.stream(call)) as iterator:
                            while True:
                                try:
                                    timeout = remaining_timeout(request.timeout_seconds)
                                    event = await asyncio.wait_for(anext(iterator), timeout)
                                except StopAsyncIteration as error:
                                    raise AiError("AI_RESPONSE_INVALID") from error
                                if event.kind == "content":
                                    size += len(event.content.encode())
                                    if size > 1048576:
                                        raise AiError("AI_RESPONSE_TOO_LARGE")
                                    parts.append(event.content)
                                    yield AiEvent(
                                        kind="delta",
                                        request_id=request.request_id,
                                        delta=event.content,
                                    )
                                else:
                                    content = require_text("".join(parts))
                                    model, stats = event.model or model, event.usage
                                    saved = await self._record(
                                        request,
                                        execution_id,
                                        started,
                                        status="completed",
                                        content=content,
                                        model=model,
                                        stats=stats,
                                        llm_response=event.llm_response,
                                    )
                                    result = AiCompletion(
                                        content=content,
                                        model=model,
                                        usage=stats,
                                        finish_reason=event.finish_reason,
                                        execution_id=execution_id,
                                        request_id=request.request_id,
                                        record_saved=saved,
                                        duration_ms=int((time.monotonic() - started) * 1000),
                                    )
                                    terminal = True
                                    yield AiEvent(
                                        kind="done",
                                        request_id=request.request_id,
                                        metadata=result.metadata(),
                                    )
                                    return
                    except (asyncio.CancelledError, GeneratorExit):
                        if not terminal:
                            await self._record(
                                request,
                                execution_id,
                                started,
                                status="cancelled",
                                content="".join(parts),
                                model=model,
                                stats=stats,
                            )
                        raise
                    except Exception as original:
                        error = (
                            original
                            if isinstance(original, AiError)
                            else AiError(
                                "AI_TIMEOUT"
                                if isinstance(original, TimeoutError)
                                else "AI_RESPONSE_INVALID"
                            )
                        )
                        await self._record(
                            request,
                            execution_id,
                            started,
                            status="failed",
                            content="".join(parts),
                            model=model,
                            stats=stats,
                            error_code=error.code,
                        )
                        terminal = True
                        yield AiEvent(
                            kind="error",
                            request_id=request.request_id,
                            code=error.code,
                            message="AI 请求未完成，请检查模型配置或服务状态",
                        )
        except AiError as error:
            if not terminal:
                yield AiEvent(
                    kind="error",
                    request_id=request.request_id,
                    code=error.code,
                    message="AI 服务当前无法接受请求",
                )

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        for provider in self.providers.values():
            await provider.aclose()
