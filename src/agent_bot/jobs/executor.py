"""定时 Agent 使用持久任务身份恢复短期授权，不借用管理员或旧聊天令牌。"""

import copy
import time
from collections.abc import Awaitable, Callable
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
from agent_bot.jobs.contracts import JobRecord
from agent_bot.jobs.prompting import delivery_context
from agent_bot.models import ChatContext, ChatMessage
from agent_bot.services.bot_config_tools import BotConfigTools
from agent_bot.services.chat_tools import ChatToolContext, build_chat_tool_registry
from agent_bot.services.multi_reply import PLAIN_REPLY_PROMPT, build_multi_reply_prompt
from agent_bot.services.tool_images import capture_tool_images
from agent_bot.services.tool_operations import JobResultEffect
from agent_bot.services.tool_sessions import ToolSessionStore
from agent_bot.state import AccessPolicy

ToolContextFactory = Callable[[JobRecord, frozenset[str]], Awaitable[ChatToolContext]]
CompletionHandler = Callable[[JobRecord, ChatToolContext, str], Awaitable[str]]


class JobAgentExecutor:
    """主进程和独立 worker 共用执行器；每次工具调用重新核对权威配置和租约。"""

    def __init__(self, agent_service, store, settings, *,
                 context_factory: ToolContextFactory | None = None):
        """依赖共享客户端；复制服务视图而不改动聊天中的运行时实例。"""
        self.agent = agent_service
        self.store = store
        self.settings = settings
        self.context_factory = context_factory
        self.completion_handler: CompletionHandler | None = None

    def bind_context_factory(
        self, factory: ToolContextFactory, handler: CompletionHandler,
    ) -> None:
        """QQ 队列就绪后绑定实时会话依赖，热刷新时为新执行器重新绑定。"""
        self.context_factory = factory
        self.completion_handler = handler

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
            messages=(delivery_context(job), ChatMessage(
                role="system", content=(build_multi_reply_prompt(stored.config)
                                        if stored.config.chat_multi_reply_enabled
                                        else PLAIN_REPLY_PROMPT),
            )),
            prompt=job.prompt, session_id=job.session_id, request_id=f"ai-job-{job.id}",
            timeout_seconds=120,
        )
        snapshot = await self.agent.catalog.snapshot(request)
        # 与普通 Agent 相同，工具由创建时授权、当前角色及入口权限共同决定。
        # 不另设定时工具名单；缺少依赖时由原工具返回明确错误，不静默换模型。
        tools = set(saved.tools)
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
        context = await self.context_factory(job, frozenset(tools)) if self.context_factory else (
            ChatToolContext(
                session_id=job.session_id, user_id=job.sender_id,
                bot_user_id=job.bot_id, allowed_tools=frozenset(tools),
                chat_context=ChatContext(botId=job.bot_id, senderId=job.sender_id,
                                         scene=job.scene, groupId=job.group_id),
                deadline_at=time.monotonic() + 120,
            )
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
        # 继续使用当前 Agent 的适配器和资源，仅将聊天桥替换成新签发的任务令牌。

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
                    definition = next(item for item in bound.definitions if item.name == call.name)
                    # 远程工具由服务绑定和白名单授权，不要求重复登记到本地工具列表。
                    if (definition.source != "mcp" and current.agent
                            and call.name not in current.agent.tools):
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
                if context.operation_store is not None and context.job_id is not None:
                    saved_result = await context.operation_store.completed(context.job_id,
                                                                           "job_result")
                    if isinstance(saved_result, JobResultEffect):
                        return SimpleNamespace(content=saved_result.content)
                with capture_tool_images():
                    if (context.workflow_collector is not None
                            and context.workflow_collector.queued_task_id is not None):
                        # 提交回执跨租约恢复后，不再调用模型或重复提交已成功的图片任务。
                        content = "绘图任务已提交"
                    else:
                        content = (await agent.complete(request, authority)).content
                    if self.completion_handler is not None:
                        content = await self.completion_handler(job, context, content)
                    return SimpleNamespace(content=content)
            finally:
                self.agent.active -= 1
