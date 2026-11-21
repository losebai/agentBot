"""验证管理端 Agent 的提案工具不越过入口或角色授权。"""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from agent_bot.admin.agent_chat import AgentChatProbe
from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority, ToolCall
from agent_bot.agent.errors import AgentError
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.dsh.proposal_client import DshProposalTool
from agent_bot.dsh.proposals import (
    ProposalDecisionInput,
    ProposalInbox,
    ProposalInput,
    VerificationInput,
)


class NoRemote:
    """只提供空远程目录，验证不连接 DSH 或模型。"""

    @asynccontextmanager
    async def open(self, _servers, **_options):
        """提供离线工具目录。"""
        yield SimpleNamespace(tools=(), warnings=())


@pytest.mark.parametrize(("entry", "selected", "allowed"), [
    ("admin", False, True), ("admin", True, False), ("qq", True, False),
    ("admin", True, True),
])
async def test_proposal_requires_management_request_and_agent_selection(entry, selected, allowed):
    """未取得双重授权不接触收件箱；成功只写入待审查内容。"""
    inbox = ProposalInbox()
    tool = DshProposalTool(inbox)
    name = tool.definition.name
    runtime = ToolRuntime(NoRemote(), dsh_tools=tool)
    probe = AgentChatProbe(SimpleNamespace(agent_service=SimpleNamespace(tool_runtime=runtime)))
    authority = (
        probe.authority(allow_dsh_proposal=allowed) if entry == "admin"
        else ExecutionAuthority(entry="qq")
    )
    snapshot = SimpleNamespace(agent=SimpleNamespace(tools=(name,) if selected else ()), mcps=())
    request = AgentRequest(prompt="请提交一项改进提案", session_id="s", request_id="r")
    call = ToolCall(call_id="c", name=name, arguments={"summary": "明确队列状态提示"})
    async with runtime.open(snapshot, request, authority) as tools:
        if entry == "admin" and selected and allowed:
            result = await tools.call(call)
            item, = inbox.list()
            assert item.source == "taobot_agent" and item.summary == "明确队列状态提示"
            assert json.loads(result.content) == {"status": "pending_review", "id": item.id}
        else:
            assert name not in {item.name for item in tools.definitions}
            with pytest.raises(AgentError, match="AGENT_TOOL_UNAUTHORIZED"):
                await tools.call(call)
            assert inbox.list() == ()


async def test_management_status_tool_returns_no_external_text():
    """仅授权状态工具，不隐式开放提交；报告文本不会进入模型。"""
    inbox = ProposalInbox()
    item = inbox.submit(ProposalInput(summary="private proposal"), source="dsh")
    inbox.decide(item.id, ProposalDecisionInput(decision="accept", note="private note"))
    inbox.record_verification(
        item.id, VerificationInput(status="unknown", summary="private report"),
    )
    provider = DshProposalTool(inbox)
    name = provider.reader.definition.name
    runtime = ToolRuntime(NoRemote(), dsh_tools=provider)
    probe = AgentChatProbe(SimpleNamespace(agent_service=SimpleNamespace(tool_runtime=runtime)))
    request = AgentRequest(prompt="检查提案状态", session_id="s", request_id="r")
    snapshot = SimpleNamespace(agent=SimpleNamespace(tools=(name,)), mcps=())
    async with runtime.open(snapshot, request, probe.authority(allow_dsh_proposal=True)) as tools:
        assert [definition.name for definition in tools.definitions] == [name]
        result = await tools.call(ToolCall(
            call_id="lookup", name=name, arguments={"proposal_id": item.id},
        ))
    assert json.loads(result.content) == {
        "id": item.id, "status": "accepted", "dsh_reported_status": "unknown",
    }
