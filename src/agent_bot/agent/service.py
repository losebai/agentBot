"""智能体运行配置预算、配置快照、输入租约、取消和尽力保存的记录。"""

import asyncio
import time
import uuid
from contextlib import AsyncExitStack, aclosing
from datetime import datetime, timezone

import anyio

from agent_bot.agent.contracts import (
    AgentCompletion,
    AgentEvent,
    AgentModelCall,
    RunFinish,
    RunStart,
    StepWrite,
    TurnMessage,
)
from agent_bot.agent.engine import AgentEngine, PreparedRun
from agent_bot.agent.errors import PARTIAL_REPLY_ERRORS, AgentError
from agent_bot.agent.model_routing import AgentModelRouter
from agent_bot.agent.persona import compose_system_prompt
from agent_bot.agent.tools.policy import LEGACY_TOOLS
from agent_bot.ai.context import DEFAULT_CONTEXT_MAX_CHARS, qq_source_with_mood
from agent_bot.ai.contracts import TokenUsage
from agent_bot.ai.errors import AiError
from agent_bot.database_pool import finish_database_write
from agent_bot.media.contracts import MediaOwner, MediaScope
from agent_bot.media.inputs import ImagePreparer
from agent_bot.media.store import finish_cleanup
from agent_bot.models import LlmRequestOptions
from agent_bot.services.chat_timing import chat_stage
from agent_bot.services.llm_timing import record_timing, timing_scope
from agent_bot.services.reply_text import contains_tool_call_markup
from agent_bot.services.request_deadline import (
    clear_request_deadline,
    remaining_timeout,
    request_deadline,
)


class AgentService:
    """入口间共用执行限制，媒体资源由外层进程持有。"""

    def __init__(
        self,
        catalog,
        records,
        model_credentials,
        providers,
        tool_runtime,
        *,
        media_store=None,
        material_store=None,
        image_downloader=None,
        maximum_images=4,
        maximum_tool_calls: int | None = None,
        maximum_context_chars: int = DEFAULT_CONTEXT_MAX_CHARS,
        evolution=None,
    ):
        """注入运行配置调用预算和媒体边界，不在构造时下载或读文件。"""
        self.catalog, self.records, self.credentials = catalog, records, model_credentials
        self.providers, self.tool_runtime = providers, tool_runtime
        self.active = 0
        self.media_store, self.image_downloader = media_store, image_downloader
        self.material_store = material_store
        self.maximum_images = min(maximum_images, 8)
        self.maximum_tool_calls = maximum_tool_calls
        if maximum_context_chars <= 0:
            raise ValueError("context character limit must be positive")
        self.maximum_context_chars = maximum_context_chars
        self.evolution = evolution

    @property
    def active_requests(self) -> int:
        """暴露实际活动请求数，完成和取消沿用既有 finally 归还计数。"""
        return self.active

    async def readiness(self, agent_code=None):
        return await self.catalog.readiness(agent_code)

    async def _prepare(self, request, authority, execution_id, inputs):
        """固定能力与协议后分离全局指令，再准备角色、凭据和媒体，不扩大工具授权。"""
        with chat_stage("agent_catalog"):
            snapshot = await self.catalog.snapshot(request)
        if (snapshot.agent and set(snapshot.agent.tools) & LEGACY_TOOLS) or any(
            s.code == "laya" for s in snapshot.mcps
        ):
            raise AgentError("AGENT_CAPABILITY_NOT_MIGRATED", status_code=422)
        if authority.entry == "admin" or (
            snapshot.agent and request.mcp_services is None and request.tools != ()
        ):
            # 命名 Agent 的远程授权来自已保存的同事务快照，不再叠加 QQ 全局名单。
            # 本地 QQ 工具、会话令牌及显式服务请求仍沿用入口授权；通知不会走继承路径。
            authority = authority.model_copy(
                update={"allowed_mcp_services": tuple(s.code for s in snapshot.mcps)}
            )
        model = snapshot.resolved
        scope = MediaScope(
            owner=MediaOwner(entry=authority.entry, session_id=request.session_id),
            execution_id=execution_id,
            execution_kind="agent",
        )
        if (authority.entry == "admin" and request.image_urls) or (
            authority.entry == "qq" and request.attachment_ids
        ):
            raise AgentError("MEDIA_INPUT_UNAUTHORIZED", status_code=403)
        has_images = bool(
            request.image_urls or request.attachment_ids or request.image_material_ids
        )
        if (
            has_images
            and request.tools is not None
            and not set(request.tools) <= set(authority.allowed_tools)
        ):
            raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
        options = LlmRequestOptions(
            **{
                **(snapshot.agent.options.model_dump(exclude_none=True) if snapshot.agent else {}),
                **request.options.model_dump(exclude_none=True),
            }
        )
        router = AgentModelRouter(
            snapshot, self.providers, self.credentials, options,
            has_images=has_images, timeout_seconds=request.timeout_seconds,
        )
        model, provider, credential = router.resolved, router.provider, router.credential
        # 全局运行配置是唯一预算来源；旧预设和请求 max_steps 仅保留兼容，不参与执行。
        maximum = self.maximum_tool_calls
        # 在执行图合并系统前缀前移走全局设定；Agent 人设和任务规则继续进入 input。
        messages = [TurnMessage(
            role=m.role, text=m.content, current_context=m.current_context,
            history_request_id=m.history_request_id,
        ) for m in request.messages if not (
            model.provider.protocol == "openai-responses"
            and m.role == "system" and m.global_prompt and not m.current_context
        )]
        if not messages or messages[-1].role != "user":
            messages.append(TurnMessage(role="user", text=request.prompt))
        habits = ''
        mood = profile = ''
        if request.role_snapshot is not None:
            messages.insert(0, TurnMessage(role="system", text=request.role_snapshot))
        elif snapshot.agent:
            messages.insert(0, TurnMessage(role="system", text=compose_system_prompt(
                snapshot.agent.system_prompt, snapshot.agent.personality_prompt,
            )))
        if self.evolution is not None and request.interaction:
            # 本轮只读已有习惯，新来源异步学习，模型判断不能阻塞正文或传播超时。
            with chat_stage("agent_habits"):
                habits = await self.evolution.suggestions(
                    snapshot.agent.id if snapshot.agent else None, request, authority,
                )
                mood, profile = await self.evolution.person_context(
                    snapshot.agent.id if snapshot.agent else None,
                )
        if mood and authority.entry == "qq" and request.messages:
            text = qq_source_with_mood(request.messages[-1], mood)
            if text is not None:
                messages[-1] = messages[-1].model_copy(update={"text": text})
                mood = ''
        person = "\n".join(part for part in (mood, profile) if part)
        images = ()
        if has_images:
            if len(request.image_urls or request.attachment_ids or request.image_material_ids
                   ) > self.maximum_images:
                raise AgentError("MEDIA_TOO_MANY_IMAGES", status_code=422)
            if request.image_material_ids:
                if self.material_store is None:
                    raise AgentError("MATERIAL_NOT_INITIALIZED", status_code=503)
                prepared = []
                for id in request.image_material_ids:
                    async with self.material_store.open_content(id, owner=scope.owner) as file:
                        data = await finish_database_write(file.read)
                    prepared.append(await ImagePreparer().prepare_async(data, None))
                    ImagePreparer().prepare_many(prepared, maximum_count=self.maximum_images)
                images = tuple(prepared)
            elif request.attachment_ids:
                if self.media_store is None:
                    raise AgentError("MEDIA_NOT_READY", status_code=503)
                images = await inputs.enter_async_context(
                    self.media_store.bind_inputs(request.attachment_ids, scope)
                )
            else:
                if self.image_downloader is None:
                    raise AgentError("MEDIA_NOT_READY", status_code=503)
                downloaded = []
                for url in request.image_urls:
                    downloaded.append(await self.image_downloader.fetch(url))
                    ImagePreparer().prepare_many(downloaded, maximum_count=self.maximum_images)
                images = tuple(downloaded)
            model_images = ImagePreparer().prepare_many(images, maximum_count=self.maximum_images)
            current_text = messages[-1].text
            if request.attachment_ids:
                # 输入租约已核对当前会话归属；引用只进入尾部资料，不改写发布工具定义。
                current_text = (
                    "[本次上传的图片资产 ID]\n" + ", ".join(request.attachment_ids)
                    + "\n[/本次上传的图片资产 ID]\n"
                    "以上仅为当前会话附件引用，不代表用户要求发布或授予额外工具权限。\n"
                    + current_text
                )
            messages[-1] = messages[-1].model_copy(update={
                "text": current_text, "images": model_images,
            })
        if person:
            messages.insert(-1, TurnMessage(role='system', text=person, current_context=True))
        call = AgentModelCall(
            resolved=model,
            credential=credential,
            messages=tuple(messages),
            options=options,
            timeout_seconds=remaining_timeout(request.timeout_seconds),
        )
        return PreparedRun(
            execution_id, request, snapshot, authority, call, maximum, scope, images, router,
            evolution_prompt=habits,
            maximum_context_chars=self.maximum_context_chars,
        ), provider

    async def complete(self, request, authority):
        """失败携带已上报用量和成功回执数，允许的 QQ 中断还保留正常草稿。"""
        text, result = "", None
        completed_tool_calls = 0
        async with aclosing(self.stream(request, authority)) as events:
            async for event in events:
                if event.kind == "model_start":
                    text = ""
                elif event.kind == "text_delta":
                    text += event.delta or ""
                elif event.kind == "tool_result" and not event.code:
                    completed_tool_calls += 1
                elif event.kind == "error":
                    raise AgentError(
                        event.code or "AGENT_FAILED", status_code=event.status_code or 502,
                        partial_content=text if (
                            authority.entry == "qq" and event.code in PARTIAL_REPLY_ERRORS
                            and not contains_tool_call_markup(text)
                        ) else "",
                        completed_tool_calls=completed_tool_calls, usage=event.usage,
                    )
                elif event.kind == "done":
                    result = AgentCompletion(content=text, **event.metadata.model_dump())
        if result is None:
            raise AgentError("AGENT_FAILED")
        return result

    async def stream(self, request, authority):
        """归档每轮模型和工具步骤，实时流不转发思考，退出前归还输入租约。"""
        if self.active >= 8:
            raise AgentError("AGENT_BUSY", status_code=429)
        self.active += 1
        execution_id, started = uuid.uuid4().hex, time.monotonic()
        sequence, text, saved, prepared = 0, "", True, None
        pending_tools: dict[str, tuple[AgentEvent, float]] = {}
        begun, final, error_code, status = False, None, None, "failed"
        inputs = AsyncExitStack()
        artifacts = []

        def event(kind, **values):
            """分配执行内序号；失败事件携带终止前已经收到的模型用量。"""
            nonlocal sequence
            sequence += 1
            if kind == "error" and prepared is not None:
                values["usage"] = prepared.reported_usage
            return AgentEvent(kind=kind, execution_id=execution_id, sequence=sequence, **values)

        async def save(method, value):
            """记录故障只影响保存标记；独立记录每次归档等待，不触发重复执行。"""
            nonlocal saved
            record_started, record_status = time.monotonic(), "failed"
            try:
                timeout = remaining_timeout(min(request.timeout_seconds, 10))
                await asyncio.wait_for(method(value), timeout)
                record_status = "completed"
                return True
            except asyncio.CancelledError:
                record_status = "cancelled"
                raise
            except Exception:
                saved = False
                return False
            finally:
                record_timing("agent_record", execution_id, record_started,
                              status=record_status, operation=method.__name__)

        try:
            with request_deadline(request.timeout_seconds), timing_scope(execution_id):
                try:
                    prepare_started, prepare_status = time.monotonic(), "failed"
                    try:
                        timeout = remaining_timeout(request.timeout_seconds)
                        prepared, provider = await asyncio.wait_for(
                            self._prepare(request, authority, execution_id, inputs), timeout
                        )
                        prepare_status = "completed"
                    except asyncio.CancelledError:
                        prepare_status = "cancelled"
                        raise
                    finally:
                        record_timing("agent_prepare", execution_id, prepare_started,
                                      status=prepare_status)
                    begun = await save(
                        self.records.begin,
                        RunStart(
                            execution_id=execution_id,
                            session_id=request.session_id,
                            request_id=request.request_id,
                            entry=authority.entry,
                            model=prepared.call.resolved.model.upstream_model,
                            prompt=request.prompt,
                            revisions=prepared.snapshot.revisions,
                            request_context={
                                'agent_code': request.agent_code,
                                'model_routes': {
                                    'primary': prepared.snapshot.resolved.model.reference,
                                    'fallback': prepared.snapshot.fallback.model.reference
                                    if prepared.snapshot.fallback else None,
                                },
                                'model': prepared.call.resolved.model.upstream_model,
                                'messages': [
                                    {'role': message.role, 'content': message.text}
                                    for message in prepared.call.messages
                                ],
                                'options': prepared.call.options.model_dump(exclude_none=True),
                                'tools': list(prepared.authority.allowed_tools),
                                'mcp_services': list(prepared.authority.allowed_mcp_services),
                                'max_steps': prepared.max_steps,
                            },
                            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                        ),
                    )
                    yield event("start")

                    async def execute():
                        """工具上下文和模型循环共用本次请求的资源期限。"""
                        tools_started = time.monotonic()
                        async with self.tool_runtime.open(
                            prepared.snapshot,
                            request,
                            prepared.authority,
                            media_scope=prepared.media_scope,
                            images=prepared.images,
                        ) as tools:
                            # 包含本地工具装配和记忆标签读取，不能只用 MCP 网络准备代替。
                            record_timing("agent_tools_prepare", execution_id,
                                          tools_started, status="completed")
                            if prepared.model_router.initial_warning:
                                yield AgentEvent(
                                    kind="warning", execution_id=execution_id, sequence=0,
                                    code="AGENT_MODEL_FORWARDED",
                                    message=prepared.model_router.initial_warning,
                                )
                            for warning in tools.warnings:
                                yield AgentEvent(
                                    kind="warning",
                                    execution_id=execution_id,
                                    sequence=0,
                                    code=warning.code,
                                    message=warning.service_code,
                                )
                            async with aclosing(
                                AgentEngine(provider).run(prepared, tools)
                            ) as events:
                                async for item in events:
                                    yield item

                    async with aclosing(execute()) as stream:
                        while True:
                            try:
                                timeout = remaining_timeout(request.timeout_seconds)
                                item = await asyncio.wait_for(anext(stream), timeout)
                            except StopAsyncIteration:
                                break
                            if item.kind == "done":
                                final = item.metadata
                                continue
                            sequence += 1
                            item = item.model_copy(update={"sequence": sequence})
                            if item.kind == "model_start":
                                text = ""
                            if item.kind == "text_delta":
                                text += item.delta or ""
                            if item.kind == "artifact":
                                artifacts.append(item.attachment)
                            if item.kind == "tool_start":
                                pending_tools[item.call_id] = (item, time.monotonic())
                            elif item.kind == "tool_result":
                                pending_tools.pop(item.call_id, None)
                            if begun and item.kind in {
                                "model_start",
                                "model_end",
                                "tool_start",
                                "tool_result",
                                "warning",
                            }:
                                await save(
                                    self.records.append_step,
                                    StepWrite(
                                        execution_id=execution_id,
                                        sequence=sequence,
                                        turn=item.turn,
                                        kind=item.kind,
                                        tool=item.tool,
                                        call_id=item.call_id,
                                        duration_ms=item.duration_ms,
                                        status="failed"
                                        if item.code
                                        else "completed"
                                        if item.kind in {"tool_result", "model_end"}
                                        else "started",
                                        summary=item.message
                                        if item.code == "AGENT_MODEL_FORWARDED"
                                        else item.code or "",
                                        arguments=item.arguments,
                                        result=item.result,
                                    ),
                                )
                            if item.kind == "model_end":
                                continue
                            yield item
                    if final is None:
                        raise AgentError("AGENT_MODEL_RESPONSE_INVALID")
                    status = "completed"
                except (asyncio.CancelledError, GeneratorExit):
                    status, error_code = "cancelled", "AGENT_CANCELLED"
                    raise
                except asyncio.TimeoutError:
                    error_code = "AGENT_TIMEOUT"
                    yield event("error", code=error_code, message="Agent 执行超时", status_code=504)
                except AiError as error:
                    error_code = error.code
                    yield event(
                        "error",
                        code=error.code,
                        message="Agent 未能完成请求",
                        status_code=error.status_code,
                    )
                except Exception:
                    error_code = "AGENT_INTERNAL_ERROR"
                    yield event(
                        "error", code=error_code, message="Agent 未能完成请求", status_code=500
                    )
                finally:
                    # 模型预算已耗尽时仍用 save 的最多十秒完成归档，不能重启模型或工具。
                    with anyio.CancelScope(shield=True), clear_request_deadline():
                        if not begun and prepared is None:
                            # 目录、素材或协议准备阶段也可能失败；保留原请求，不能只剩后续说明。
                            begun = await save(self.records.begin, RunStart(
                                execution_id=execution_id, session_id=request.session_id,
                                request_id=request.request_id, entry=authority.entry,
                                model=request.model or request.agent_code or "unresolved",
                                prompt=request.prompt,
                                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                                request_context={
                                    "stage": "prepare", "model": request.model,
                                    "agent_code": request.agent_code,
                                    "messages": [
                                        message.model_dump() for message in request.messages
                                    ],
                                    "options": request.options.model_dump(exclude_none=True),
                                    "tools": request.tools, "mcp_services": request.mcp_services,
                                },
                            ))
                        if begun:
                            for pending_tool, pending_started in pending_tools.values():
                                sequence += 1
                                # 已收到的校验失败由图逐项归档，其余在途调用只能标为结果未知。
                                await save(
                                    self.records.append_step,
                                    StepWrite(
                                        execution_id=execution_id,
                                        sequence=sequence,
                                        turn=pending_tool.turn,
                                        kind="tool_result",
                                        tool=pending_tool.tool,
                                        call_id=pending_tool.call_id,
                                        status="unknown",
                                        summary="AGENT_TOOL_OUTCOME_UNKNOWN",
                                        arguments=pending_tool.arguments,
                                        result={
                                            "error_code": (
                                                error_code or "AGENT_TOOL_OUTCOME_UNKNOWN"
                                            ),
                                            "outcome": "unknown",
                                        },
                                        duration_ms=int(
                                            (time.monotonic() - pending_started) * 1000
                                        ),
                                    ),
                                )
                            await save(
                                self.records.finish,
                                RunFinish(
                                    execution_id=execution_id,
                                    status=status,
                                    content=text,
                                    duration_ms=int((time.monotonic() - started) * 1000),
                                    model=final.model if final else None,
                                    usage=(prepared.reported_usage if prepared else None)
                                    or TokenUsage(),
                                    error_code=error_code,
                                ),
                            )
                if status == "completed":
                    if self.evolution is not None and request.interaction:
                        agent = prepared.snapshot.agent
                        self.evolution.after_reply(
                            agent.id if agent else None, request, prepared.authority, text,
                            personality_prompt=agent.personality_prompt if agent else '',
                        )
                    final = final.model_copy(
                        update={
                            "record_saved": saved,
                            "duration_ms": int((time.monotonic() - started) * 1000),
                            "attachments": tuple(artifacts),
                        }
                    )
                    yield event("done", metadata=final)
        finally:
            try:
                await finish_cleanup(inputs.aclose())
            finally:
                self.active -= 1
                record_timing("agent_total", execution_id, started, status=status)

    async def aclose(self):
        """先停止本代人格学习，再释放模型；关闭学习失败仍释放业务客户端。"""
        try:
            if self.evolution is not None:
                await self.evolution.aclose()
        finally:
            for provider in self.providers.values():
                await provider.aclose()
