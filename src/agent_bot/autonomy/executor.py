"""持续智能体的有限 Agent 工具步骤；不借用 QQ 会话或后台管理员工具权限。"""

import copy
from contextlib import asynccontextmanager

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.ai.errors import AiError
from agent_bot.database_pool import finish_database_write


class AutonomyAgentExecutor:
    """只运行已确认角色的只读文字步骤，并在每个工具边界复核宿主状态。"""

    def __init__(self, agent, store, settings):
        """Agent 客户端由独立 worker 持有，任务存储决定实际租约和策略。"""
        self.agent, self.store, self.settings = agent, store, settings

    async def __call__(self, claim, text_request, snapshot):
        """一次步骤至多一次工具调用加一次模型收尾，预算已由领取事务预留。"""
        async def authorize():
            """总暂停、身份暂停、取消和角色编辑均不能被已发现工具越过。"""
            current = await finish_database_write(self.settings.load)
            if current.config.chat_active_actions_paused:
                raise AiError("AUTONOMY_ACTION_PAUSED", status_code=403)
            await self.store.authorize_agent_step(claim)

        await authorize()
        tools = tuple(sorted(set(claim["policy"]["allowed_tools"]) & set(snapshot.agent.tools)))
        agent = copy.copy(self.agent)
        runtime = copy.copy(self.agent.tool_runtime)
        agent.tool_runtime = runtime
        agent.maximum_tool_calls = 1
        # fallback 会增加未预留的模型尝试；持续步骤失败由持久状态机处理。
        fixed = snapshot.model_copy(update={"mcps": (), "fallback": None})

        class FixedCatalog:
            """绑定模型和角色来自刚核验的快照，准备期间不切到不同版本。"""

            async def snapshot(self, request):
                """准备及工具调用都检查当前租约，实际请求使用同一版本。"""
                await authorize()
                return fixed

        agent.catalog = FixedCatalog()
        original_open = runtime.open

        @asynccontextmanager
        async def checked_open(*args, **kwargs):
            """原运行时继续负责参数验证和资源释放，外层只加宿主复核。"""
            async with original_open(*args, **kwargs) as bound:
                original_call = bound.call

                async def checked_call(call):
                    """工具不能沿用暂停或修改前的权限。"""
                    await authorize()
                    return await original_call(call)

                bound.call = checked_call
                yield bound

        runtime.open = checked_open
        request = AgentRequest(
            agent_code=snapshot.agent.code, interaction=False,
            prompt=text_request.prompt, role_snapshot=text_request.messages[0].content,
            session_id=text_request.session_id, request_id=text_request.request_id,
            tools=tools, mcp_services=(), options=text_request.options, timeout_seconds=60,
        )
        # admin 仅作平台无关内部记录入口；此运行时没有宿主、媒体及聊天适配器。
        authority = ExecutionAuthority(entry="admin", allowed_tools=tools)
        if self.agent.active >= 8:
            raise AiError("AGENT_BUSY", status_code=429)
        self.agent.active += 1
        agent.active = 0
        try:
            return await agent.complete(request, authority)
        finally:
            self.agent.active -= 1
