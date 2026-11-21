"""验证 DSH Agent 工具只接受显式授权和受控参数。"""

import json

import pytest

from agent_bot.dsh.bridge import DshGateway
from agent_bot.dsh.contracts import DshCallResponse
from agent_bot.dsh.tool import DSH_TOOLS, DshToolArguments, DshToolProvider
from agent_bot.services.chat_tools import ChatToolContext, ChatToolError


class FakeBridge:
    async def call(self, request):
        """离线回显已抵达桥接端的操作和工作区，不回传会话内容。"""
        return DshCallResponse(
            request_id=request.context.request_id, status="completed",
            result={"operation": request.operation, "workspace": request.context.workspace_id,
                    "session": request.context.session_id},
        )


def context(*tools):
    return ChatToolContext(session_id="qq_session", user_id="user", allowed_tools=frozenset(tools))


@pytest.mark.asyncio
async def test_dsh_tool_requires_agent_authorization():
    provider = DshToolProvider(DshGateway(FakeBridge()))
    with pytest.raises(ChatToolError) as error:
        await provider.execute("dsh_tree", {}, context())
    assert error.value.code == "FORBIDDEN"


@pytest.mark.asyncio
async def test_dsh_tool_forwards_only_bound_session_and_operation():
    provider = DshToolProvider(DshGateway(FakeBridge()))
    result = await provider.execute("dsh_search", {"query": "error"}, context("dsh_search"))
    assert json.loads(result) == {"operation": "search", "workspace": "agentbot", "session": None}
    assert DSH_TOOLS == {"dsh_status", "dsh_read", "dsh_search", "dsh_tree"}


def test_dsh_tool_arguments_forbid_command_fields():
    with pytest.raises(ValueError):
        DshToolArguments.model_validate({"command": "Get-ChildItem"})
    with pytest.raises(ValueError):
        DshToolArguments.model_validate({"workspace_id": "other"})
