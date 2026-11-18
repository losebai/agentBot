"""独立定时任务进程：读取权威配置、领取到期任务，空闲休眠且不连接 QQ。"""

import argparse
import asyncio
import json
import logging
from collections.abc import Sequence

from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.mcp.client import McpConnector
from agent_bot.agent.mcp.credentials import McpCredentials
from agent_bot.agent.records import AgentRunStore
from agent_bot.agent.service import AgentService
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.ai.automatic_decision import AutomaticDecisionService
from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.ai.providers.langchain import LangChainProvider
from agent_bot.ai.service import AiService
from agent_bot.ai.sessions import AiSessionStore
from agent_bot.bootstrap import database_params, load_bootstrap_config, load_startup_settings
from agent_bot.database_pool import create_database_pool, finish_database_write
from agent_bot.jobs.executor import JobAgentExecutor
from agent_bot.jobs.service import JobService
from agent_bot.jobs.store import JobStore
from agent_bot.knowledge.store import KnowledgeStore
from agent_bot.settings import SettingsStore

logger = logging.getLogger(__name__)


async def run_cycle(settings: SettingsStore, service: JobService) -> float:
    """领取前刷新开关、预算与全局指令；任务独立保留创建时的 Agent 人设。"""
    stored = await finish_database_write(settings.load)
    if stored.config.chat_job_enabled and not stored.config.chat_active_actions_paused:
        # 独立Job入口与桌面共用来源队列，每轮热更新收录授权，不沿用启动时开关。
        enabled = stored.config.chat_auto_decision_knowledge_enabled
        service.ai_service.sessions.knowledge_review_enabled = enabled
        if service.agent_executor is not None:
            service.agent_executor.agent.records.knowledge_review_enabled = enabled
        service.automatic_decision = AutomaticDecisionService(service.ai_service, stored.config)
        service.ai_service.maximum_context_chars = stored.config.chat_llm_context_max_chars
        service.ai_service.providers["openai-responses"].system_prompt = (
            stored.config.chat_system_prompt
        )
        await service.run_due()
    return stored.config.chat_job_poll_seconds


async def serve(*, once: bool = False, inspect_id: str | None = None) -> None:
    """装配全局指令和文本模型；任务人设来自快照，退出时释放客户端与连接池。"""
    params = database_params(load_bootstrap_config())
    stored = await finish_database_write(load_startup_settings)
    pool = create_database_pool(params)
    ai = None
    connector = None
    try:
        store = JobStore(params, connect=pool.connect)
        if inspect_id is not None:
            history = await store.inspect(inspect_id)
            print(json.dumps(history, ensure_ascii=False, default=str, indent=2))
            return
        ai = AiService(
            AiCatalog(params, connect=pool.connect),
            AiSessionStore(params, connect=pool.connect),
            CredentialResolver(),
            {protocol: LangChainProvider(protocol, system_prompt=stored.config.chat_system_prompt)
             for protocol in ("openai-chat", "openai-responses", "ollama")},
            max_concurrent_requests=1,
            maximum_context_chars=stored.config.chat_llm_context_max_chars,
        )
        settings = SettingsStore(params, connect=pool.connect, static_config=stored.config)
        connector = McpConnector(McpCredentials(), reuse_connections=True)
        agent = AgentService(
            AgentCatalog(params, connect=pool.connect), AgentRunStore(params, connect=pool.connect),
            CredentialResolver(), ai.providers, ToolRuntime(
                connector, knowledge_store=KnowledgeStore(params, connect=pool.connect),
            ),
            maximum_tool_calls=stored.config.chat_agent_max_steps,
            maximum_context_chars=stored.config.chat_llm_context_max_chars,
        )
        executor = JobAgentExecutor(agent, store, settings)
        service = JobService(store, ai, executor, authorize_job=executor.authorize)
        while True:
            try:
                delay = await run_cycle(settings, service)
            except Exception as error:
                if once:
                    raise
                # 配置读取失败时本轮不执行；不沿用旧的启用开关越过暂停边界。
                logger.error("Worker 本轮失败：error=%s", type(error).__name__)
                delay = stored.config.chat_job_poll_seconds
            if once:
                return
            await asyncio.sleep(delay)
    finally:
        try:
            if ai is not None:
                await ai.aclose()
        finally:
            try:
                if connector is not None:
                    await connector.aclose()
            finally:
                await pool.aclose()


def run(argv: Sequence[str]) -> int:
    """提供任务或纯记忆维护模式，单轮检查与本机审计均不开放网页进程控制。"""
    parser = argparse.ArgumentParser(prog="taobot worker")
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--memory-only", action="store_true", help="仅整理记忆和生成每日复盘")
    kind.add_argument(
        "--autonomy", action="store_true", help="执行持续身份的事件、计划和自我状态循环")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="仅运行一轮检查和执行")
    mode.add_argument("--inspect", metavar="JOB_ID", help="查看任务及执行审计，不调用模型")
    arguments = parser.parse_args(argv)
    if (arguments.memory_only or arguments.autonomy) and arguments.inspect is not None:
        parser.error("--memory-only/--autonomy cannot be combined with --inspect")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        if arguments.autonomy:
            from agent_bot.autonomy.worker import serve as serve_autonomy

            asyncio.run(serve_autonomy(once=arguments.once))
        elif arguments.memory_only:
            from agent_bot.memory.worker import serve as serve_memory

            asyncio.run(serve_memory(once=arguments.once))
        else:
            asyncio.run(serve(once=arguments.once, inspect_id=arguments.inspect))
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        logger.error("Worker 停止：error=%s", type(error).__name__)
        return 1
    return 0
