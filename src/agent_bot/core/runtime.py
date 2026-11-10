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
from agent_bot.ai.routing import RoutedModelGuard, RoutingAiClient
from agent_bot.ai.service import AiService
from agent_bot.ai.sessions import AiSessionStore
from agent_bot.config import RuntimeConfig
from agent_bot.database_pool import MySqlConnectionPool
from agent_bot.evolution.service import EvolutionService
from agent_bot.evolution.store import EvolutionStore
from agent_bot.integrations.gpt_sovits import GptSoVitsClient
from agent_bot.integrations.tagged_memory_store import TaggedMemoryStore
from agent_bot.integrations.workflow_store import WorkflowStore
from agent_bot.jobs.executor import JobAgentExecutor
from agent_bot.jobs.service import JobService
from agent_bot.jobs.store import JobStore
from agent_bot.jobs.tools import JobTools
from agent_bot.knowledge.store import KnowledgeStore
from agent_bot.media.download import QQImageDownloader
from agent_bot.media.providers import MediaProvider
from agent_bot.media.resources import MediaResources
from agent_bot.media.service import MediaGenerationService
from agent_bot.models import LlmRequestOptions
from agent_bot.services.request_deadline import remaining_timeout
from agent_bot.settings import (
    DatabaseParams,
    SettingsStore,
)

if TYPE_CHECKING:
    from agent_bot.integrations.comfy import ComfyClient
    from agent_bot.plugins.comfy.plugin import ComfyPlugin, ComfyResources
    from agent_bot.services.workflow_execution import WorkflowExecutionService


@dataclass(frozen=True, slots=True, repr=False)
class CoreRuntimeState:
    """宿主拥有公共客户端，Comfy 资源由插件委托管理，QQ 只借用引用。"""

    config: RuntimeConfig
    ai_client: RoutingAiClient
    model_guard: RoutedModelGuard
    agent_catalog: AgentCatalog
    mcp_connector: McpConnector
    comfy_client: ComfyClient | None
    workflow_service: WorkflowExecutionService | None
    tts_client: GptSoVitsClient | None
    comfy_resources: ComfyResources | None = None
    comfy_owner: ComfyPlugin | None = None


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

    tts_client: GptSoVitsClient | None = None
    if (
        config.chat_tts_enabled
        and config.chat_tts_url is not None
        and config.chat_tts_reference_audio_path is not None
        and config.chat_tts_reference_text is not None
    ):
        tts_client = GptSoVitsClient(
            url=config.chat_tts_url,
            reference_audio_path=config.chat_tts_reference_audio_path,
            reference_text=config.chat_tts_reference_text,
            reference_language=config.chat_tts_reference_language,
            text_language=config.chat_tts_text_language,
            output_directory=config.chat_tts_output_directory,
            speed_factor=config.chat_tts_speed,
            timeout_seconds=config.chat_tts_timeout_seconds,
            max_input_chars=config.chat_tts_max_input_chars,
            max_audio_bytes=config.chat_tts_max_audio_bytes,
            max_concurrent_requests=config.chat_queue_media_workers,
        )

    media_service = MediaGenerationService(
        catalog, CredentialResolver(), MediaProvider(), media_resources,
    ) if media_resources is not None else None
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
        },
        ToolRuntime(
            mcp_connector,
            chat_tool_bridge,
            bilibili_tools=bilibili_tools,
            sticker_tools=sticker_tools,
            # 配置热刷新会排空旧请求再发布新核心，调用始终复核本代主人集合。
            host_tools=HostTools(lambda: config.superusers),
            knowledge_store=(knowledge_store if knowledge_store is not None else
                             KnowledgeStore(database, connect=database_pool.connect)),
            job_tools=JobTools(job_store) if config.chat_job_enabled else None,
            material_store=media_resources.materials if media_resources else None,
            media_store=media_resources.store if media_resources else None,
            admin_media_tools=AdminMediaTools(
                config,
                workflow_service,
                tts_client,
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
            memories=TaggedMemoryStore(database, connect=database_pool.connect,
                secret=config.chat_session_secret.get_secret_value()),
            automatic_decision=AutomaticDecisionService(evolution_ai, config),
        ),
    )
    job_executor = JobAgentExecutor(
        agent_service, job_store,
        SettingsStore(database, connect=database_pool.connect, static_config=config),
    )
    ai_client = RoutingAiClient(
        python_service,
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
                if state.tts_client is not None:
                    await state.tts_client.aclose()
