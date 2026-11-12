"""定时 Agent 使用持久任务身份恢复短期授权，不借用管理员或旧聊天令牌。"""

import copy
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

from pydantic import SecretStr

from agent_bot.admin.settings import SettingsService
from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.agent.tools.chat import ChatToolBridge
from agent_bot.agent.tools.host import HostTools
from agent_bot.ai.errors import AiError
from agent_bot.database_pool import finish_database_write
from agent_bot.integrations.mcp import ChatMcpServer
from agent_bot.jobs.prompting import delivery_context
from agent_bot.models import ChatContext
from agent_bot.services.bot_config_tools import BotConfigTools
from agent_bot.services.chat_tools import ChatToolContext, build_chat_tool_registry
from agent_bot.services.tool_sessions import ToolSessionStore
from agent_bot.state import AccessPolicy

# 无现场附件/群成员/真人记忆来源的定时任务只开放可独立恢复的工具。
SCHEDULED_TOOLS = frozenset({
    "read_url", "knowledge_search", "bot_config_get", "bot_config_update", "ls", "bash",
})


class JobAgentExecutor:
    """主进程和独立 worker 共用执行器；每次工具调用重新核对权威配置和租约。"""

    def __init__(self, agent_service, store, settings):
        """依赖共享客户端；复制服务视图而不改动聊天中的运行时实例。"""
        self.agent = agent_service
        self.store = store
        self.settings = settings

    async def authorize(self, job):
        """决策前和工具调用前均核对权威配置、原始身份和持久租约。"""
        stored = await finish_database_write(self.settings.load)
        config = stored.config
        policy = AccessPolicy(
            allowed_users=config.chat_allowed_users, allowed_groups=config.chat_allowed_groups,
            blocked_users=config.chat_blocked_users, blocked_groups=config.chat_blocked_groups,
            allow_all=config.chat_allow_all,
        )
        if (not config.chat_job_enabled or config.chat_active_actions_paused
                or not config.chat_mcp_enabled
                or not policy.allows(user_id=job.sender_id, group_id=job.group_id)
                or not await self.store.lease_active(job.id, job.lease_token)):
            raise AiError("JOB_EXECUTION_UNAUTHORIZED", status_code=403)
        return stored

    async def __call__(self, job):
        """恢复原身份和投递计划，收紧角色授权及 MCP 绑定后运行 Agent 工具循环。"""
        async def authorize():
            """执行中仍复核撤权，统一许可不能替代每项工具的授权。"""
            return await self.authorize(job)

        stored = await authorize()
        saved = job.execution_context
        request = AgentRequest(
            agent_code=job.agent_code, model=None if job.agent_code else job.model,
            role_snapshot=job.system_prompt, interaction=False,
            messages=(delivery_context(job),),
            prompt=job.prompt, session_id=job.session_id, request_id=f"ai-job-{job.id}",
            timeout_seconds=120,
        )
        snapshot = await self.agent.catalog.snapshot(request)
        tools = set(saved.tools) & SCHEDULED_TOOLS
        if snapshot.agent:
            tools &= set(snapshot.agent.tools)
        if job.sender_id not in stored.config.superusers:
            tools -= {"bot_config_update", "ls", "bash"}
        mcps = set(saved.mcp_tools)
        if snapshot.agent:
            mcps &= {item.code for item in snapshot.mcps}
        else:
            mcps &= set(stored.config.chat_mcp_services)
        request = request.model_copy(update={"mcp_services": tuple(sorted(mcps))})
        # 每项任务拥有新的令牌存储；关闭上下文必定撤销，不将令牌写回数据库。
        tokens = ToolSessionStore(ttl_seconds=120, max_sessions=1)
        server = ChatMcpServer(store=tokens, registry=build_chat_tool_registry(),
                               allowed_hosts=["localhost"])
        context = ChatToolContext(
            session_id=job.session_id, user_id=job.sender_id,
            bot_user_id=job.bot_id, allowed_tools=frozenset(tools),
            chat_context=ChatContext(botId=job.bot_id, senderId=job.sender_id,
                                     scene=job.scene, groupId=job.group_id),
            deadline_at=time.monotonic() + 120,
        )
        live = SimpleNamespace(config=stored.config, revision=stored.revision)
        config_tools = BotConfigTools(SettingsService(self.settings, live))
        context.bot_config_tools = config_tools

        class CheckedBridge(ChatToolBridge):
            """原身份只负责承载；每个工具边界重新检查宿主开关及当前主人。"""

            async def context(self, authority):
                """更新主人集合，使任务等待期间的撤权立即生效。"""
                latest = await authorize()
                live.config, live.revision = latest.config, latest.revision
                return await super().context(authority)

            async def call(self, call, authority):
                """配置工具也必须经过同一动态授权边界。"""
                await self.context(authority)
                return await super().call(call, authority)

        bridge = CheckedBridge(server)
        agent = copy.copy(self.agent)
        runtime = copy.copy(self.agent.tool_runtime)
        agent.tool_runtime = runtime
        runtime.chat_bridge = bridge
        runtime.host_tools = HostTools(lambda: live.config.superusers)
        # 现场媒体、发送附件、群成员与记忆来源不属于可恢复的定时执行上下文。
        runtime.bilibili_tools = runtime.sticker_tools = None
        runtime.admin_media_tools = runtime.job_tools = None
        runtime.material_store = runtime.media_store = None

        original_catalog = self.agent.catalog

        class ScheduledCatalog:
            """每次读取当前目录时，将远程白名单收紧到创建时的授权范围。"""

            async def snapshot(self, value):
                """不保存远程凭据，执行时解析当前服务并限制旧任务的权限上限。"""
                current = await original_catalog.snapshot(value)
                servers = []
                for server in current.mcps:
                    if server.code not in mcps:
                        continue
                    before = set(saved.mcp_tools[server.code])
                    now = set(server.allowed_tools)
                    allowed = now if "*" in before else before if "*" in now else before & now
                    servers.append(server.model_copy(update={
                        "allowed_tools": tuple(sorted(allowed)),
                    }))
                return current.model_copy(update={"mcps": tuple(servers)})

        agent.catalog = ScheduledCatalog()
        agent.maximum_tool_calls = stored.config.chat_agent_max_steps
        agent.maximum_context_chars = stored.config.chat_llm_context_max_chars
        # 远程工具同样在实际调用前复核暂停及租约，不能仅校验本地配置工具。
        original_open = runtime.open

        @asynccontextmanager
        async def checked_open(*args, **kwargs):
            """保留原资源释放顺序，包裹处理器前的权限复核。"""
            async with original_open(*args, **kwargs) as bound:
                original_call = bound.call

                async def checked_call(call):
                    """当前角色撤销的工具和远程服务也不得继续使用。"""
                    await bridge.context(authority)
                    current = await agent.catalog.snapshot(request)
                    if current.agent and call.name in SCHEDULED_TOOLS:
                        if call.name not in current.agent.tools:
                            raise AiError("JOB_EXECUTION_UNAUTHORIZED", status_code=403)
                    if not current.agent and not mcps <= set(live.config.chat_mcp_services):
                        raise AiError("JOB_EXECUTION_UNAUTHORIZED", status_code=403)
                    # 已建立连接不能在目录编辑后继续使用旧地址、凭据或白名单。
                    opened = args[0]
                    revisions = {server.code: server.revision for server in current.mcps}
                    if any(revisions.get(server.code) != server.revision
                           for server in opened.mcps):
                        raise AiError("JOB_EXECUTION_UNAUTHORIZED", status_code=403)
                    return await original_call(call)

                bound.call = checked_call
                yield bound

        runtime.open = checked_open
        async with tokens.open(context) as token:
            authority = ExecutionAuthority(entry="qq", allowed_tools=tuple(sorted(tools)),
                                           allowed_mcp_services=tuple(sorted(mcps)),
                                           chat_token=SecretStr(token))
            # 复制的执行视图共享底层客户端；活动计数仍计入原服务，防止并发预算失真。
            if self.agent.active >= 8:
                raise AiError("AGENT_BUSY", status_code=429)
            self.agent.active += 1
            agent.active = 0
            try:
                return await agent.complete(request, authority)
            finally:
                self.agent.active -= 1
