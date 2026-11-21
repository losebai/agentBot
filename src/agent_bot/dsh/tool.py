"""把 DSH 只读能力装配为显式授权的 Agent 工具。"""

from __future__ import annotations

import json
import uuid

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent_bot.agent.contracts import ToolDefinition
from agent_bot.dsh.bridge import DshGateway, new_context
from agent_bot.dsh.contracts import DshCallRequest
from agent_bot.dsh.loop_guard import DshCallLimitError
from agent_bot.services.chat_tools import ChatToolContext, ChatToolError

DSH_TOOLS = frozenset({"dsh_status", "dsh_read", "dsh_search", "dsh_tree"})


class DshToolArguments(BaseModel):
    """模型只提交查询，不能更改部署绑定的工作区或提供凭据。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    query: str | None = Field(default=None, max_length=1000)


class DshToolProvider:
    """在每次 Agent 调用时保留真实会话授权，再进入 DSH 只读网关。"""

    def __init__(self, gateway: DshGateway) -> None:
        """接收模块专用网关，不向通用本机工具借权。"""
        self.gateway = gateway

    def definitions(self) -> tuple[ToolDefinition, ...]:
        """只有 Agent 显式授权工具名时，ToolPolicy 才会选中这些定义。"""
        schema = DshToolArguments.model_json_schema()
        return tuple(
            ToolDefinition(
                name=name,
                source="builtin",
                input_schema=schema,
                description=(
                    "通过受控 DSH Bridge 读取绑定工作区或搜索代码；"
                    "不执行写入、命令、测试、部署或发布操作。"
                ),
            )
            for name in sorted(DSH_TOOLS)
        )

    async def execute(
        self, name: str, arguments: dict[str, object], context: ChatToolContext,
    ) -> str:
        """身份来自宿主绑定的会话上下文，不接受模型传入 caller、路径或令牌。"""
        if name not in DSH_TOOLS:
            raise ChatToolError("NOT_FOUND", "DSH 工具不存在")
        if name not in context.allowed_tools:
            raise ChatToolError("FORBIDDEN", "本次请求未授权 DSH 工具")
        context.ensure_active()
        if not context.session_id.startswith("qq_"):
            raise ChatToolError("FORBIDDEN", "DSH 工具只能由 QQ 会话调用")
        try:
            args = DshToolArguments.model_validate(arguments)
        except ValidationError as error:
            raise ChatToolError("INVALID_ARGUMENT", "DSH 工具参数无效") from error
        request = DshCallRequest(
            context=new_context(uuid.uuid4().hex, "agentbot"),
            operation=name.removeprefix("dsh_"),
            input={"query": args.query} if args.query is not None else {},
        )
        try:
            response = await self.gateway.call(request)
        except DshCallLimitError as error:
            raise ChatToolError(error.code, str(error)) from error
        if response.status != "completed":
            if response.status == "failed" and response.error is not None:
                raise ChatToolError(response.error.code, response.error.message)
            raise ChatToolError("DSH_NOT_COMPLETED", "DSH 未完成本次调用")
        return json.dumps(response.result, ensure_ascii=False)


