"""管理端 Agent 的提案交接工具，不调用执行器或文件系统。"""

import asyncio
import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent_bot.agent.contracts import ToolCall, ToolDefinition, ToolResult
from agent_bot.agent.errors import AgentError
from agent_bot.dsh.proposals import ProposalInbox, ProposalInput, ProposalStorageError


class ProposalLookup(BaseModel):
    """仅查询一项提案，不将其他提案或自由文本带入模型。"""

    model_config = ConfigDict(extra="forbid")
    proposal_id: str = Field(min_length=32, max_length=32)


class DshProposalTool:
    """将管理端 Agent 摘要写入共享收件箱，仅返回待审查回执。"""

    definition = ToolDefinition(
        name="dsh_submit_proposal",
        source="builtin",
        description=("仅在管理员明确要求交接改进建议时提交简短摘要。"
                     "不要包含凭据、私聊原文或运行日志。提交不会启动 DSH 或执行建议。"),
        input_schema=ProposalInput.model_json_schema(),
    )

    def __init__(self, inbox: ProposalInbox) -> None:
        """使用宿主的共享收件箱，不发起回环 HTTP 或复用管理员密码。"""
        self.inbox = inbox
        self.reader = DshProposalReadTool(inbox)
        self.tools = (self, self.reader)

    @staticmethod
    def validate(arguments: dict[str, object]) -> ProposalInput:
        """整批预检和实际执行使用相同的纯文本契约。"""
        try:
            return ProposalInput.model_validate(arguments)
        except ValidationError as error:
            raise AgentError("AGENT_TOOL_ARGUMENTS_INVALID", status_code=422) from error

    async def call(self, call: ToolCall) -> ToolResult:
        """只登记待审查提案，不解释其中的内容。"""
        try:
            proposal = await asyncio.to_thread(
                self.inbox.submit, self.validate(call.arguments), source="taobot_agent",
            )
        except ProposalStorageError as error:
            raise AgentError("DSH_PROPOSAL_STORAGE", status_code=503) from error
        return ToolResult(
            call_id=call.call_id, name=call.name,
            content=json.dumps({"id": proposal.id, "status": proposal.status}),
        )


class DshProposalReadTool:
    """只回传指定提案状态；DSH 自报结果不能作为执行或部署授权。"""

    definition = ToolDefinition(
        name="dsh_get_proposal_status",
        source="builtin",
        description=("凭提案编号查看人工处置及 DSH 自报的验证状态。"
                     "外部报告未独立验证，不代表可以合入或部署。"),
        input_schema=ProposalLookup.model_json_schema(),
        parallel_safe=True,
    )

    def __init__(self, inbox: ProposalInbox) -> None:
        """读取与提交工具共用的收件箱。"""
        self.inbox = inbox

    @staticmethod
    def validate(arguments: dict[str, object]) -> ProposalLookup:
        """标识只接受服务端生成的形式，schema 不依赖远端正则支持。"""
        try:
            lookup = ProposalLookup.model_validate(arguments)
        except ValidationError as error:
            raise AgentError("AGENT_TOOL_ARGUMENTS_INVALID", status_code=422) from error
        if re.fullmatch(r"[a-f0-9]{32}", lookup.proposal_id) is None:
            raise AgentError("AGENT_TOOL_ARGUMENTS_INVALID", status_code=422)
        return lookup

    async def call(self, call: ToolCall) -> ToolResult:
        """不回传提案、审查备注或验证报告的任意文本，避免引入模型指令。"""
        proposal_id = self.validate(call.arguments).proposal_id
        item = next((item for item in self.inbox.list() if item.id == proposal_id), None)
        body = {"code": "DSH_PROPOSAL_NOT_FOUND"} if item is None else {
            "id": item.id,
            "status": item.status,
            "dsh_reported_status": item.verification.status if item.verification else None,
        }
        return ToolResult(
            call_id=call.call_id, name=call.name, is_error=item is None,
            content=json.dumps(body),
        )
