"""公共 AI、Agent 和媒体快照的构建与释放，不依赖 QQ 生命周期。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.mcp.client import McpConnector
from agent_bot.agent.mcp.credentials import McpCredentials
from agent_bot.agent.records import AgentRunStore
from agent_bot.agent.service import AgentService
from agent_bot.agent.tools.chat import ChatToolBridge
from agent_bot.agent.tools.host import HostTools
from agent_bot.agent.tools.media import AdminMediaTools
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.ai.automatic_decision import AutomaticDecisionService
from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.ai.providers.langchain import LangChainProvider
from agent_bot.ai.providers.mossapi import MossApiProvider
from agent_bot.ai.routing import RoutedModelGuard, RoutingAiClient
from agent_bot.ai.service import AiService
from agent_bot.ai.sessions import AiSessionStore
from agent_bot.config import RuntimeConfig
from agent_bot.database_pool import MySqlConnectionPool
from agent_bot.evolution.service import EvolutionService
from agent_bot.evolution.store import EvolutionStore
from agent_bot.integrations.tagged_memory_store import TaggedMemoryStore
from agent_bot.integrations.workflow_store import WorkflowStore
from agent_bot.jobs.executor import JobAgentExecutor
from agent_bot.jobs.service import JobService
from agent_bot.jobs.store import JobStore
from agent_bot.jobs.tools import JobTools
from agent_bot.knowledge.enhancement import KnowledgeEnhancement
from agent_bot.knowledge.review import KnowledgeReviewStore
from agent_bot.knowledge.store import KnowledgeStore
from agent_bot.media.download import QQImageDownloader
from agent_bot.media.providers import MediaProvider
from agent_bot.media.resources import MediaResources
from agent_bot.media.service import MediaGenerationService
from agent_bot.memory.admission import TopicAdmission
from agent_bot.memory.buffer import MemoryBufferStore
from agent_bot.memory.context import MemoryContext
from agent_bot.models import LlmRequestOptions
from agent_bot.services.request_deadline import remaining_timeout
from agent_bot.settings import (
    DatabaseParams,
    SettingsStore,
)

if TYPE_CHECKING:
    from agent_bot.dsh.proposal_client import DshProposalTool
    from agent_bot.integrations.comfy import ComfyClient
    from agent_bot.plugins.comfy.plugin import ComfyPlugin, ComfyResources
    from agent_bot.plugins.gpt_sovits.plugin import GptSoVitsPlugin, GptSoVitsResources
    from agent_bot.services.workflow_execution import WorkflowExecutionService


@dataclass(frozen=True, slots=True, repr=False)
class CoreRuntimeState:
    """宿主拥有公共客户端，Comfy 与 GPT-SoVITS 资源由插件委托管理。"""

    config: RuntimeConfig
    ai_client: RoutingAiClient
    model_guard: RoutedModelGuard
    agent_catalog: AgentCatalog
    mcp_connector: McpConnector
    comfy_client: ComfyClient | None
    workflow_service: WorkflowExecutionService | None
    # 语音客户端由 GPT-SoVITS 插件持有，核心只保存当前快照的借用引用。
    tts_client: object | None
    comfy_resources: ComfyResources | None = None
    comfy_owner: ComfyPlugin | None = None
    gpt_sovits_resources: GptSoVitsResources | None = None
    gpt_sovits_owner: GptSoVitsPlugin | None = None


def build_core_state(
    config: RuntimeConfig,
    *,
    database: DatabaseParams,
    database_pool: MySqlConnectionPool,
    media_resources: MediaResources | None = None,
    workflow_store: WorkflowStore | None = None,
    chat_bridge: ChatToolBridge | None = None,
    knowledge_store: KnowledgeStore | None = None,
    bilibili_tools=None,
    sticker_tools=None,
    comfy_resources: ComfyResources | None = None,
    comfy_owner: ComfyPlugin | None = None,
    gpt_sovits_resources: GptSoVitsResources | None = None,
    gpt_sovits_owner: GptSoVitsPlugin | None = None,
    tts_client: object | None = None,
    dsh_tools: DshProposalTool | None = None,
) -> CoreRuntimeState:
    """装配公共服务；Responses 全局指令随本代配置固定，热更新重建后生效。"""
    chat_tool_bridge = chat_bridge
    catalog = AiCatalog(database, connect=database_pool.connect)
    agent_catalog = AgentCatalog(database, connect=database_pool.connect)
    mcp_connector = McpConnector(McpCredentials(), reuse_connections=True)
    job_store = JobStore(database, connect=database_pool.connect)
    python_service = AiService(
        catalog,
        AiSessionStore(database, connect=database_pool.connect,
                       knowledge_review_enabled=config.chat_auto_decision_knowledge_enabled),
        CredentialResolver(),
        {
            "openai-responses": LangChainProvider(
                "openai-responses", system_prompt=config.chat_system_prompt,
            ),
            "openai-chat": LangChainProvider("openai-chat"),
            "ollama": LangChainProvider("ollama"),
            "mossapi": MossApiProvider(),
        },
        maximum_context_chars=config.chat_llm_context_max_chars,
    )
    comfy_client = comfy_resources.client if comfy_resources is not None else None
    automatic_decision = AutomaticDecisionService(python_service, config)
    # 人格判断串行运行于独立模型服务，复用所选决策模型但不占用普通对话名额。
    evolution_ai = AiService(
        catalog, AiSessionStore(database, connect=database_pool.connect), CredentialResolver(),
        {protocol: LangChainProvider(protocol) for protocol in
         ('openai-chat', 'openai-responses', 'ollama')},
        max_concurrent_requests=1,
        maximum_context_chars=config.chat_llm_context_max_chars,
    )
    workflow_service = comfy_resources.workflow_service if comfy_resources is not None else None

    if gpt_sovits_resources is not None:
        tts_client = gpt_sovits_resources.client

    media_service = MediaGenerationService(
        catalog, CredentialResolver(), MediaProvider(), media_resources,
    ) if media_resources is not None else None
    memories = TaggedMemoryStore(database, connect=database_pool.connect,
                                 secret=config.chat_session_secret.get_secret_value())
    enhancement = KnowledgeEnhancement.from_config(config)
    search_knowledge = (KnowledgeStore(database, connect=database_pool.connect,
                                       enhancement=enhancement)
                        if enhancement is not None or knowledge_store is None else knowledge_store)
    agent_service = AgentService(
        agent_catalog,
        AgentRunStore(
            database,
            connect=database_pool.connect,
            media_store=media_resources.store if media_resources else None,
            knowledge_review_enabled=config.chat_auto_decision_knowledge_enabled,
        ),
        CredentialResolver(),
        {
            "openai-chat": LangChainProvider("openai-chat"),
            "openai-responses": LangChainProvider(
                "openai-responses", system_prompt=config.chat_system_prompt,
            ),
            "ollama": LangChainProvider("ollama"),
            "mossapi": MossApiProvider(),
        },
        ToolRuntime(
            mcp_connector,
            chat_tool_bridge,
            bilibili_tools=bilibili_tools,
            sticker_tools=sticker_tools,
            dsh_tools=dsh_tools,
            # 配置热刷新会排空旧请求再发布新核心，调用始终复核本代主人集合。
            host_tools=HostTools(lambda: config.superusers),
            knowledge_store=search_knowledge,
            job_tools=JobTools(job_store) if config.chat_job_enabled else None,
            material_store=media_resources.materials if media_resources else None,
            media_store=media_resources.store if media_resources else None,
            admin_media_tools=AdminMediaTools(
                config,
                workflow_service,
                (gpt_sovits_owner if gpt_sovits_owner is not None else tts_client),
                media_resources.store,
                comfy_client=comfy_client,
                resources=media_resources,
                image_service=media_service,
            )
            if media_resources is not None
            else None,
        ),
        media_store=media_resources.store if media_resources else None,
        material_store=media_resources.materials if media_resources else None,
        image_downloader=QQImageDownloader(remaining=lambda: remaining_timeout(15)),
        maximum_images=config.chat_max_images_per_message,
        maximum_tool_calls=config.chat_agent_max_steps,
        maximum_context_chars=config.chat_llm_context_max_chars,
        evolution=EvolutionService(
            EvolutionStore(database, connect=database_pool.connect,
                           knowledge_review_enabled=config.chat_auto_decision_knowledge_enabled),
            secret=config.chat_session_secret.get_secret_value(),
            memories=memories if config.chat_tagged_memory_enabled else None,
            automatic_decision=AutomaticDecisionService(evolution_ai, config),
        ),
    )
    job_executor = JobAgentExecutor(
        agent_service, job_store,
        SettingsStore(database, connect=database_pool.connect, static_config=config),
    )
    # 缓冲是明确启用的行为，分类复用决策模型但不依赖其他自动动作开关。
    memory_context = None
    if config.chat_auto_decision_memory_buffer_enabled:
        memory_context = MemoryContext(
            MemoryBufferStore(database),
            python_service, model=config.chat_auto_decision_model,
            timeout_seconds=config.chat_auto_decision_timeout_seconds,
            secret=config.chat_session_secret.get_secret_value(),
            promotion_policy=config.chat_memory_buffer_promotion,
            admission=(
                TopicAdmission(memories, automatic_decision)
                if config.chat_tagged_memory_enabled and not config.chat_active_actions_paused
                else None
            ),
            knowledge=(
                KnowledgeReviewStore(database, connect=database_pool.connect)
                if config.chat_auto_decision_knowledge_enabled
                and not config.chat_active_actions_paused
                else None
            ),
        )
    ai_client = RoutingAiClient(
        python_service,
        memory_context=memory_context,
        legacy_system_prompt=config.chat_system_prompt,
        automatic_decision=automatic_decision,
        timeout_seconds=config.chat_timeout_seconds,
        default_options=LlmRequestOptions(
            **{name: getattr(config, f"chat_llm_{name}") for name in LlmRequestOptions.model_fields}
        ),
        mcp_services=config.chat_mcp_services,
        media_service=media_service,
        agent_code=config.chat_python_agent_code,
        agent_max_steps=config.chat_agent_max_steps,
        agent_service=agent_service,
        job_service=JobService(job_store, python_service, job_executor,
                               automatic_decision=automatic_decision,
                               authorize_job=job_executor.authorize),
    )
    model_guard = RoutedModelGuard(
        catalog,
        agent_catalog=agent_service.catalog,
        agent_code=config.chat_python_agent_code,
    )
    return CoreRuntimeState(
        config,
        ai_client,
        model_guard,
        agent_catalog,
        mcp_connector,
        comfy_client,
        workflow_service,
        tts_client,
        comfy_resources,
        comfy_owner,
        gpt_sovits_resources,
        gpt_sovits_owner,
    )


async def close_core_state(state: CoreRuntimeState) -> None:
    """关闭公共客户端与本代 MCP 缓存，任一失败仍保证后续客户端释放。"""
    try:
        await state.ai_client.aclose()
    finally:
        try:
            await state.mcp_connector.aclose()
        finally:
            try:
                if state.comfy_resources is not None:
                    if state.comfy_owner is not None:
                        await state.comfy_owner.release(state.comfy_resources)
                    else:
                        await state.comfy_resources.aclose()
            finally:
                resources = getattr(state, "gpt_sovits_resources", None)
                owner = getattr(state, "gpt_sovits_owner", None)
                if resources is not None:
                    if owner is not None:
                        await owner.release(resources)
                    else:
                        await resources.aclose()
                elif getattr(state, "tts_client", None) is not None:
                    # 兼容未经过插件宿主装配的旧调用方。
                    await state.tts_client.aclose()
