"""验证独立提案存储在重启和写入失败时的边界。"""

from pathlib import Path

import httpx
from fastapi import FastAPI

from agent_bot.dsh.proposals import ProposalInput
from agent_bot.dsh.routes import install_dsh_api

ADMIN = "offline-admin-password"
TOKEN = "offline-dsh-token-32-characters-or-more"
DSH_HEADERS = {"Authorization": f"Bearer {TOKEN}"}
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN}"}
PROPOSALS = "/dsh/api/v1/proposals"


def make_app(path: Path) -> FastAPI:
    """以同一配置重建应用，不启动机器人或监听端口。"""
    app = FastAPI()
    install_dsh_api(app, admin_token=ADMIN, state_path=path)
    return app


async def test_handoff_survives_restart(tmp_path, monkeypatch):
    """已提交提案、审查和报告重启后仍可关联，首份报告不能被覆盖。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", TOKEN)
    path = tmp_path / "dsh" / "proposals.json"
    app = FastAPI()
    inbox = install_dsh_api(app, admin_token=ADMIN, state_path=path)
    assert inbox is not None
    proposal = inbox.submit(ProposalInput(summary="检查状态提示"), source="taobot_agent")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app(path)), base_url="http://offline.test",
    ) as client:
        decision = await client.post(
            f"/dsh/manage/v1/proposals/{proposal.id}/decision",
            headers=ADMIN_HEADERS, json={"decision": "accept"},
        )
        assert decision.status_code == 200
        report_path = f"{PROPOSALS}/{proposal.id}/verification"
        response = await client.post(
            report_path, headers=DSH_HEADERS, json={"status": "unknown", "summary": "尚未验证"},
        )
        assert response.status_code == 200
        record = response.json()["proposal"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app(path)), base_url="http://offline.test",
    ) as client:
        assert (await client.get(PROPOSALS, headers=DSH_HEADERS)).json() == {"items": [record]}
        repeated = await client.post(
            report_path, headers=DSH_HEADERS, json={"status": "passed", "summary": "不应覆盖"},
        )
        assert repeated.status_code == 404
    assert TOKEN not in path.read_text(encoding="utf-8")


async def test_write_failure_is_reported_and_does_not_publish(tmp_path, monkeypatch):
    """写入失败不返回成功，也不留下未经确认的内存状态。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", TOKEN)
    path = tmp_path / "state" / "proposals.json"
    app = make_app(path)
    path.parent.write_text("not a directory", encoding="utf-8")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        result = await client.post(PROPOSALS, headers=DSH_HEADERS, json={"summary": "离线测试"})
        assert result.status_code == 503 and str(path) not in result.text
        assert (await client.get(PROPOSALS, headers=DSH_HEADERS)).json() == {"items": []}


async def test_corrupt_snapshot_disables_only_handoff(tmp_path, monkeypatch):
    """损坏证据不会被清空覆盖，其他路由仍可访问。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", TOKEN)
    path = tmp_path / "proposals.json"
    path.write_bytes(b"invalid")
    app = make_app(path)

    @app.get("/regular")
    async def regular():
        """模拟与 DSH 无关的宿主入口。"""
        return {"ok": True}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        assert (await client.get("/regular")).json() == {"ok": True}
        assert (await client.get(PROPOSALS, headers=DSH_HEADERS)).status_code == 404
    assert path.read_bytes() == b"invalid"
