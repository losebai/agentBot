"""选择本地 AI 能力并保留请求授权和资源释放边界。"""

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from pydantic import SecretStr
from pymysql.err import DatabaseError, InterfaceError

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.agent.errors import PARTIAL_REPLY_ERRORS, AgentError
from agent_bot.agent.tools.policy import MEDIA_TOOLS
from agent_bot.ai.call_origin import failure_parent_request
from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.chat_errors import (
    ChatAiProtocolError,
    ChatAiRejectedError,
    ChatAiUnavailableError,
)
from agent_bot.ai.context import format_qq_context
from agent_bot.ai.contracts import TextRequest
from agent_bot.ai.errors import AiError
from agent_bot.ai.service import AiService
from agent_bot.media.contracts import MediaOwner
from agent_bot.memory.context import MemoryContext
from agent_bot.model_guard import ModelGuardUnavailableError, ModelNotAvailableError
from agent_bot.models import (
    ChatContext,
    ChatMediaRequest,
    ChatMediaResponse,
    ChatMessage,
    ChatToolName,
    LlmRequestOptions,
    MediaOutputType,
)
from agent_bot.state import current_conversation_source

# 独立失败说明只表达已知事实，不能沿用普通聊天的长输出额度。
FAILURE_EXPLANATION_MAX_TOKENS = 512


@contextmanager
def _memory_failure_feedback(
    failures: list[ChatMessage], stage: Literal["memory_ingest", "memory_recall"],
) -> Iterator[None]:
    """向回复模型报告单个记忆阶段的故障，不泄露异常正文或拦截取消。"""
    try:
        yield
    except (
        DatabaseError, InterfaceError, LookupError, RuntimeError, TimeoutError, ValueError,
    ) as error:
        failures.append(ChatMessage(
            role="user", current_context=True,
            content=(
                "## 记忆处理错误\n"
                "以下阶段失败，请依据当前问题和已有有效资料继续回复。"
                "不要声称该阶段成功或编造缺失的记忆。错误信息：\n"
                + json.dumps({
                    "stage": stage,
                    "code": error.code if isinstance(error, AiError) else "MEMORY_CONTEXT_ERROR",
                    "type": type(error).__name__,
                }, ensure_ascii=False)
            ),
        ))


@dataclass(frozen=True)
class AiRouteRequest:
    agent: bool = False
    web: bool = False
    tools: bool = False
    mcp: bool = False
    laya: bool = False
    images: bool = False
    videos: bool = False
    chat_tools: tuple[str, ...] = ()
    mcp_services: tuple[str, ...] = ()


@dataclass(frozen=True)
class RouteDecision:
    """预检与实际调用共享同一能力决策。"""

    backend: Literal["python"]
    capability: Literal["ordinary-text", "agent", "media", "media-image", "media-audio"]
    reason: str


def select_route(request: AiRouteRequest) -> RouteDecision:
    """仅选择本地已实现的能力，未迁移请求在调用模型前明确拒绝。"""
    if (
        request.laya
        or "soloncode" in request.chat_tools
        or "laya" in request.mcp_services
    ):
        raise AiError("AI_CAPABILITY_UNSUPPORTED", status_code=422)
    requires_agent = any(
        (
            request.agent,
            request.web,
            request.tools,
            request.mcp,
            request.chat_tools,
            request.mcp_services,
        )
    )
    if request.images or set(request.chat_tools) & MEDIA_TOOLS:
        return RouteDecision("python", "agent" if requires_agent else "media", "使用媒体能力")
    return RouteDecision("python", "agent" if requires_agent else "ordinary-text", "使用本地 AI")


class RoutedModelGuard:
    """统一使用本地模型目录，媒体调用同时检查媒体能力。"""

    def __init__(
        self, catalog: AiCatalog, *, agent_catalog=None, agent_code: str | None = None,
    ) -> None:
        """预设 Agent 使用其绑定模型；未使用预设时检查内容路由选择的模型。"""
        self.catalog = catalog
        self.agent_catalog = agent_catalog
        self.agent_code = agent_code

    async def ensure_enabled(self, model_id: str, *, capability: str = "ordinary-text") -> None:
        """入队前确认所选模型存在，执行时仍通过一致快照检查完整能力。"""
        try:
            if capability == "agent" and self.agent_code:
                snapshot = await self.agent_catalog.snapshot(AgentRequest(
                    agent_code=self.agent_code, prompt="model-preflight",
                    session_id="model-preflight", request_id="model-preflight",
                    mcp_services=(),
                ))
                resolved = snapshot.resolved
            else:
                resolved = await self.catalog.resolve(model_id)
            if capability.startswith("media-"):
                media = resolved.model.media
                if not resolved.model.media_initialized:
                    raise AiError("MEDIA_NOT_INITIALIZED", status_code=503)
                if (
                    resolved.provider.protocol == "ollama"
                    or (capability == "media-image" and media.image_api_profile == "none")
                    or (capability == "media-audio" and not media.audio_chat_enabled)
                ):
                    raise AiError("MEDIA_CAPABILITY_UNSUPPORTED", status_code=422)
        except AiError as error:
            # 预设、工具及媒体配置拒绝不能被误标成模型缺失。
            if error.status_code != 503 and error.code not in {
                "AI_MODEL_NOT_FOUND", "AI_MODEL_DISABLED", "AI_PROVIDER_DISABLED",
                "AGENT_MODEL_UNAVAILABLE",
            }:
                raise ChatAiRejectedError(
                    error.code, error_code=error.code, status_code=error.status_code,
                ) from error
            exception = (
                ModelGuardUnavailableError
                if error.status_code == 503
                else ModelNotAvailableError
            )
            raise exception(error.code) from error


class RoutingAiClient:
    """统一调用本地文本、Agent 和媒体服务。"""

    def __init__(
        self,
        python_service: AiService,
        *,
        timeout_seconds: float,
        default_options: LlmRequestOptions,
        mcp_services: Sequence[str],
        agent_service=None,
        agent_code: str | None = None,
        agent_max_steps: int | None = None,
        web_search_max_steps: int | None = None,
        media_service=None,
        job_service=None,
        automatic_decision=None,
        memory_context: MemoryContext | None = None,
        legacy_system_prompt: str | None = None,
    ) -> None:
        """服务随运行时快照更新，媒体存储由进程负责释放。"""
        self.python_service = python_service
        self.timeout_seconds = min(timeout_seconds, 300)
        self.default_options, self.mcp_services = default_options, mcp_services
        self.agent_service, self.agent_code = agent_service, agent_code
        self.agent_max_steps, self.web_search_max_steps = agent_max_steps, web_search_max_steps
        self.media_service = media_service
        self.job_service = job_service
        self.automatic_decision = automatic_decision
        self.memory_context = memory_context
        self.legacy_system_prompt = legacy_system_prompt

    async def current_agent_name(self, chat_context: ChatContext) -> str:
        """机器人称呼使用当前运行角色名称，事件上下文不改变主仓预设选择。"""
        if self.agent_service is None:
            raise AiError("AGENT_NOT_INITIALIZED", status_code=503)
        return await self.agent_service.catalog.get_agent_name(self.agent_code)

    async def current_system_prompt(self) -> str | None:
        """按当前预设读取人设；空字符串是明确清空，只有未选择 Agent 时返回 None。"""
        if not self.agent_code:
            return None
        if self.agent_service is None:
            raise AiError("AGENT_NOT_INITIALIZED", status_code=503)
        return await self.agent_service.catalog.get_system_prompt(self.agent_code)

    def _without_legacy_system_prompt(
        self, messages: Sequence[ChatMessage],
    ) -> tuple[ChatMessage, ...]:
        """仅移除已知全局人设，任务规则、用户原话和本轮可信状态保持原位。"""
        if self.legacy_system_prompt is None:
            return tuple(messages)
        legacy = self.legacy_system_prompt.strip()
        return tuple(
            message for message in messages
            if not (message.role == "system" and not message.current_context
                    and message.content.strip() == legacy)
        )

    async def _system_messages(self, messages: Sequence[ChatMessage]) -> tuple[ChatMessage, ...]:
        """系统调用继承 Agent 人设并保留任务约束，不带入技能、工具或历史会话。"""
        role = await self.current_system_prompt()
        if role is None:
            return tuple(messages)
        result = [ChatMessage(role="system", content=role)] if role.strip() else []
        result.extend(self._without_legacy_system_prompt(messages))
        return tuple(result)

    async def run_due_jobs(self):
        """执行一次本地到期任务，调度器负责功能开关与运行时租约。"""
        if self.job_service is not None:
            await self.job_service.run_due()

    async def pending_jobs(self, bot_id, after=None):
        """结果读取不确认消费，已生成正文由持久 QQ 队列投递。"""
        if self.job_service is None:
            raise AiError("JOB_NOT_INITIALIZED", status_code=503)
        return await self.job_service.pending_jobs(bot_id, after)

    async def acknowledge_job(self, bot_id, job_id):
        """关闭开关后仍允许确认已完成的在途投递。"""
        if self.job_service is None:
            raise AiError("JOB_NOT_INITIALIZED", status_code=503)
        try:
            await self.job_service.acknowledge_job(bot_id, job_id)
        except AiError as error:
            # 数据库确认故障沿用队列的可重试类别，已发送的分段不再重发。
            exception = ChatAiUnavailableError if error.status_code >= 500 else ChatAiRejectedError
            raise exception(error.code, status_code=error.status_code,
                            error_code=error.code) from error

    async def autonomy_delivery_allowed(self, job_id: str, secret: str) -> bool:
        """每段自主汇报发送前检查数据库宿主策略，关闭权限后已入队结果也需等待。"""
        from agent_bot.autonomy.store import AutonomyStore

        if self.job_service is None:
            return False
        jobs = self.job_service.store
        store = AutonomyStore(jobs.params, connect=jobs.connect, secret=secret)
        return await store.delivery_allowed(job_id)

    async def autonomy_context(self, job, secret: str) -> str:
        """为明确启用的真实会话恢复已有身份，原话归档不从模型拼装提示词提取。"""
        import json
        from datetime import datetime, timezone

        from agent_bot.autonomy.contracts import EpisodeCreate
        from agent_bot.autonomy.store import AutonomyStore
        from agent_bot.jobs.contracts import JobOwner

        if self.job_service is None:
            return ''
        jobs = self.job_service.store
        store = AutonomyStore(jobs.params, connect=jobs.connect, secret=secret)
        owner = JobOwner(bot_id=job.bot_id, session_id=job.session_id, sender_id=job.user_id,
                         scene=job.scene, group_id=job.group_id)
        profile = await store.for_owner(owner)
        if profile is None:
            return ''
        if not profile['policy']['paused'] and job.memory_source_text:
            await store.ingest(profile['id'], EpisodeCreate(
                event_id='qq:' + str(job.source_message_id or job.request_id),
                text=job.memory_source_text[:8000],
                occurred_at=datetime.fromtimestamp(
                    job.source_message_time or job.created_at, timezone.utc),
                task_requested=job.memory_source_text.startswith('/自主任务 '),
            ))
        return ('持续身份设定：' + json.dumps(profile['identity'], ensure_ascii=False)
                + '\n当前状态(与事实记忆分开)：'
                + json.dumps(profile['state'], ensure_ascii=False)
                + '\n以上身份来自持久设定。状态不是用户事实，'
                + '不宣称具有意识或已执行尚未完成的任务。')

    def route(self, request: AiRouteRequest) -> RouteDecision:
        """仅无命名 Agent 时采用全局服务；预设绑定在执行快照中读取。"""
        if request.agent and not self.agent_code and self.mcp_services:
            from dataclasses import replace

            request = replace(request, mcp_services=tuple(self.mcp_services))
        return select_route(request)

    def media_route(self, output_type: MediaOutputType) -> RouteDecision:
        """直接生成独立于 Agent，预检检查实际媒体类型。"""
        if output_type not in {"IMAGE", "AUDIO"}:
            raise ValueError("invalid media output")
        return RouteDecision(
            "python",
            "media-image" if output_type == "IMAGE" else "media-audio",
            "使用本地媒体能力",
        )

    async def complete(
        self,
        *,
        model: str,
        session_id: str,
        prompt: str,
        messages: Sequence[ChatMessage],
        request_id: str,
        user: str | None = None,
        chat_context: ChatContext | None = None,
        image_urls: Sequence[str] = (),
        image_material_ids: Sequence[str] = (),
        video_urls: Sequence[str] = (),
        use_agent: bool = True,
        use_web_search: bool = True,
        request_options: LlmRequestOptions | None = None,
        chat_tools: Sequence[ChatToolName] = (),
        tool_session_token: str | None = None,
        laya_decision: bool = False,
        allow_knowledge: bool = True,
        allow_tools: bool = True,
    ) -> str:
        """记忆失败交给回复模型继续处理；事实表达仍关闭工具并保留原调用授权。"""
        route = AiRouteRequest(
            agent=use_agent,
            web=use_web_search,
            tools=bool(chat_tools),
            mcp=bool(self.mcp_services and use_agent and not self.agent_code),
            laya=laya_decision,
            images=bool(image_urls or image_material_ids),
            videos=bool(video_urls),
            chat_tools=tuple(chat_tools),
        )
        decision = self.route(route)
        if tool_session_token and decision.capability == "ordinary-text":
            raise ValueError("ordinary text cannot carry tool credentials")
        options = request_options or self.default_options
        if failure_parent_request.get() is not None:
            options = options.model_copy(update={
                "max_tokens": min(
                    options.max_tokens or FAILURE_EXPLANATION_MAX_TOKENS,
                    FAILURE_EXPLANATION_MAX_TOKENS,
                ),
            })
        memory_context = self.memory_context
        binding = current_conversation_source.get()
        if binding is not None and (
            binding.request_id != request_id or binding.session_id != session_id
        ):
            binding = None
        try:
            messages = tuple(messages) or (ChatMessage(role="user", content=prompt),)
            if decision.capability in {"ordinary-text", "media"}:
                messages = await self._system_messages(messages)
            elif decision.capability == "agent" and self.agent_code:
                # 命名 Agent 自行注入人设；移除旧全局人设后再添加本轮资料。
                messages = self._without_legacy_system_prompt(messages)
            messages = format_qq_context(
                messages or (ChatMessage(role="user", content=prompt),), chat_context,
            )
            if memory_context is not None and binding is not None:
                failures: list[ChatMessage] = []
                with _memory_failure_feedback(failures, "memory_ingest"):
                    await memory_context.ingest(
                        binding, request_id=request_id, allow_knowledge=allow_knowledge,
                    )
                with _memory_failure_feedback(failures, "memory_recall"):
                    messages = await memory_context.with_reply_context(messages, binding)
                if failures:
                    messages = (*messages[:-1], *failures, messages[-1])
            if decision.capability in {"agent", "media"}:
                if self.agent_service is None:
                    raise AiError("AGENT_NOT_INITIALIZED", status_code=503)
                vision_only = decision.capability == "media"
                names = (
                    ()
                    if vision_only or not allow_tools
                    else tuple(chat_tools) + (("read_url",) if use_web_search else ())
                )
                agent_code = None if vision_only else self.agent_code
                # None 从同一 Agent 快照继承绑定；空元组仍表示明确关闭全部远程服务。
                # 命名 Agent 不读取全局名单，避免远程服务在 QQ 入口被再次过滤。
                services = None if agent_code and use_agent and allow_tools else (
                    tuple(self.mcp_services)
                    if use_agent and not vision_only and allow_tools else ()
                )
                # 共享知识仍与命名 Agent 的显式工具配置取交集，不改变普通对话路径。
                if (allow_tools and allow_knowledge and use_agent and self.agent_code
                        and not vision_only):
                    names += ("knowledge_search", "material_search", "material_get")
                request = AgentRequest(
                    agent_code=agent_code,
                    interaction=use_agent and not laya_decision,
                    model=None if agent_code else model,
                    image_urls=tuple(image_urls),
                    image_material_ids=tuple(image_material_ids),
                    tools=() if vision_only or not allow_tools else None,
                    session_id=session_id,
                    prompt=prompt,
                    request_id=request_id,
                    messages=messages,
                    mcp_services=services,
                    # 普通聊天与联网工具共用设置预算，不再读取旧联网轮次字段。
                    max_steps=self.agent_max_steps,
                    options=options,
                    timeout_seconds=self.timeout_seconds,
                )
                authority = ExecutionAuthority(
                    entry="qq",
                    allowed_tools=names,
                    allowed_mcp_services=services or (),
                    chat_token=SecretStr(tool_session_token) if tool_session_token else None,
                )
                return (await self.agent_service.complete(request, authority)).content
            request = TextRequest(
                model=model,
                session_id=session_id,
                prompt=prompt,
                request_id=request_id,
                messages=messages,
                options=options,
                timeout_seconds=self.timeout_seconds,
            )
            return (await self.python_service.complete(request)).content
        except AiError as error:
            # 仅采用本次 QQ 请求实际产生的文字，失败记录仍由 Agent 保存。
            if (
                isinstance(error, AgentError) and error.code in PARTIAL_REPLY_ERRORS
                and error.partial_content.strip()
            ):
                return error.partial_content
            # 上游 HTTP 5xx 对外统一为 502，仍应保留不可用类别，不能误报请求被拒绝。
            if error.status_code in {503, 504, 429} or error.code == "AI_UPSTREAM_UNAVAILABLE":
                exception = ChatAiUnavailableError
            elif error.code.startswith("AI_RESPONSE"):
                exception = ChatAiProtocolError
            else:
                exception = ChatAiRejectedError
            raise exception(
                error.code, status_code=error.status_code, error_code=error.code,
                completed_tool_calls=(
                    error.completed_tool_calls if isinstance(error, AgentError) else 0
                ),
                usage=error.usage if isinstance(error, AgentError) else None,
            ) from error

    async def generate_media(
        self,
        *,
        model: str,
        session_id: str,
        prompt: str | None,
        messages: Sequence[ChatMessage],
        request_id: str,
        output_type: MediaOutputType,
        timeout_seconds: float,
        max_bytes: int,
        image_format: str | None,
        voice: str | None,
        audio_format: str | None,
        user: str,
    ) -> ChatMediaResponse:
        """通过本地媒体服务生成一次结果，失败直接返回清晰错误。"""
        try:
            if self.media_service is None:
                raise AiError("MEDIA_NOT_INITIALIZED", status_code=503)
            request = ChatMediaRequest(
                model=model,
                session_id=session_id,
                prompt=prompt,
                messages=tuple(messages),
                request_id=request_id,
                output_type=output_type,
                timeout_seconds=max(1, int(min(timeout_seconds, 120))),
                max_bytes=max_bytes,
                image_format=image_format,
                voice=voice,
                audio_format=audio_format,
                user=user,
            )
            result = await self.media_service.generate(
                request, MediaOwner(entry="qq", session_id=session_id)
            )
            return result.response
        except AiError as error:
            exception = (
                ChatAiUnavailableError
                if error.status_code in {503, 504, 429}
                else ChatAiRejectedError
            )
            raise exception(
                error.code, status_code=error.status_code, error_code=error.code
            ) from error

    async def aclose(self) -> None:
        """释放当前快照的客户端，进程媒体存储由外层最后释放。"""
        try:
            try:
                if self.agent_service is not None:
                    await self.agent_service.aclose()
            finally:
                if self.media_service is not None:
                    await self.media_service.aclose()
        finally:
            await self.python_service.aclose()
