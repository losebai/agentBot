"""离线验证 MCP 客户端通过专用令牌完成提案交接。"""

import asyncio
import json
import sys

import httpx
import pytest
from fastapi import FastAPI
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from agent_bot.dsh.mcp_handoff import build_server
from agent_bot.dsh.proposals import ProposalInput
from agent_bot.dsh.routes import install_dsh_api

ADMIN = "offline-admin-password"
TOKEN = "offline-dsh-token-32-characters-or-more"
ORIGIN = "http://127.0.0.1:8080"


async def test_mcp_reads_and_reports_without_admin_credentials(monkeypatch):
    """通过真实 MCP 工具协议读取 Agent 提案；只有管理员接受后才收报告。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", TOKEN)
    app = FastAPI()
    inbox = install_dsh_api(app, admin_token=ADMIN)
    assert inbox is not None
    proposal = inbox.submit(ProposalInput(summary="改善状态提示"), source="taobot_agent")
    transport = httpx.ASGITransport(app=app)
    server = build_server(ORIGIN, TOKEN, transport=transport)
    report = {"proposal_id": proposal.id, "status": "unknown", "summary": "未能完成验证"}

    async with Client(server, mode="legacy") as mcp:
        tools = await mcp.list_tools()
        assert {tool.name for tool in tools.tools} == {
            "list_proposals", "get_proposal_status", "submit_proposal", "report_verification",
        }
        submitted = await mcp.call_tool("submit_proposal", {"summary": "来自 DSH 的审查建议"})
        assert not submitted.is_error
        listed = await mcp.call_tool("list_proposals", {})
        assert not listed.is_error
        external, item = json.loads(listed.content[0].text)["items"]
        assert external["source"] == "dsh" and external["status"] == "pending_review"
        assert item["id"] == proposal.id and item["status"] == "pending_review"
        denied = await mcp.call_tool("report_verification", report)
        assert denied.is_error

        async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as admin:
            response = await admin.post(
                f"/dsh/manage/v1/proposals/{proposal.id}/decision",
                headers={"Authorization": f"Bearer {ADMIN}"}, json={"decision": "accept"},
            )
        assert response.status_code == 200

        received = await mcp.call_tool("report_verification", report)
        assert not received.is_error
        result = json.loads(received.content[0].text)["proposal"]
        assert result["status"] == "accepted"
        assert result["verification"]["status"] == "unknown"
        status = await mcp.call_tool("get_proposal_status", {"proposal_id": proposal.id})
        assert not status.is_error
        assert json.loads(status.content[0].text) == {
            "id": proposal.id, "status": "accepted", "verification_status": "unknown",
        }
        duplicate = await mcp.call_tool("report_verification", {**report, "status": "passed"})
        assert duplicate.is_error
    stored = next(item for item in inbox.list() if item.id == proposal.id)
    assert stored.verification is not None and stored.verification.status == "unknown"


async def test_stdio_entrypoint_discovers_tools_without_starting_taobot():
    """以前台测试持有子进程管道，验证真实 stdio 握手及退出。"""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "agent_bot.dsh.mcp_handoff"],
        env={"TAOBOT_HANDOFF_ORIGIN": ORIGIN, "TAOBOT_HANDOFF_TOKEN": TOKEN},
    )
    async with asyncio.timeout(15), Client(params, mode="legacy") as client:
        tools = await client.list_tools()
        assert {tool.name for tool in tools.tools} == {
            "list_proposals", "get_proposal_status", "submit_proposal", "report_verification",
        }


@pytest.mark.parametrize("origin", ["https://example.com:443", f"{ORIGIN}/other"])
def test_mcp_destination_cannot_be_external_or_a_path(origin):
    """配置只能指向带显式端口的本机 taobot 源。"""
    with pytest.raises(ValueError):
        build_server(origin, TOKEN)
