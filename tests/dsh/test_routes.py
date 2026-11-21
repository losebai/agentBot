"""验证 DSH API 默认关闭且绝不复用管理员令牌。"""

import httpx
import pytest
from fastapi import FastAPI

from agent_bot.dsh.routes import install_dsh_api

ADMIN = "admin-token-that-is-at-least-32-characters-long"
DSH = "dsh-token-that-is-at-least-32-characters-long"
STATUS_PATH = "/dsh/api/v1/status"
DSH_PROPOSALS = "/dsh/api/v1/proposals"
ADMIN_PROPOSALS = "/dsh/manage/v1/proposals"
VERIFICATION_SUFFIX = "/verification"


@pytest.mark.parametrize(("enabled", "token"), [("0", DSH), ("1", ""), ("1", ADMIN)])
async def test_dsh_api_is_absent_without_explicit_distinct_credentials(monkeypatch, enabled, token):
    """关闭、缺少凭据或复用管理员凭据时均不注册探针。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", enabled)
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", token)
    app = FastAPI()
    install_dsh_api(app, admin_token=ADMIN)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        assert (await client.get(STATUS_PATH)).status_code == 404


async def test_dsh_api_uses_separate_token(monkeypatch):
    """探针不接受匿名或管理员调用，不开放其他管理能力。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", DSH)
    app = FastAPI()
    install_dsh_api(app, admin_token=ADMIN)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        assert (await client.get(STATUS_PATH)).status_code == 401
        rejected = await client.get(STATUS_PATH, headers={"Authorization": f"Bearer {ADMIN}"})
        assert rejected.status_code == 401
        headers = {"Authorization": f"Bearer {DSH}"}
        response = await client.get(STATUS_PATH, headers=headers)
        assert response.status_code == 200
        assert response.json()["capabilities"] == [
            "status", "improvement_proposals", "verification_reports",
        ]
        assert response.headers["cache-control"] == "no-store"
        proposal = await client.post(
            DSH_PROPOSALS, headers=headers,
            json={"summary": "审查 DSH 集成的权限边界"},
        )
        assert proposal.status_code == 202
        assert proposal.json()["status"] == "pending_review"
        assert proposal.json()["proposal"]["source"] == "dsh"
        rejected_admin = await client.post(
            ADMIN_PROPOSALS, headers=headers,
            json={"summary": "bad"},
        )
        assert rejected_admin.status_code == 401
        request_review = await client.post(
            ADMIN_PROPOSALS, headers={"Authorization": f"Bearer {ADMIN}"},
            json={"summary": "请审查重复消息的处理"},
        )
        assert request_review.status_code == 202
        assert request_review.json()["proposal"]["source"] == "taobot_admin"
        listing = await client.get(DSH_PROPOSALS, headers=headers)
        assert listing.status_code == 200
        assert [row["id"] for row in listing.json()["items"]] == [
            request_review.json()["proposal"]["id"], proposal.json()["proposal"]["id"],
        ]
        assert (await client.post("/dsh/api/v1/tasks", headers=headers)).status_code == 404
        proposal_id = proposal.json()["proposal"]["id"]
        detail_path = f"{DSH_PROPOSALS}/{proposal_id}"
        assert (await client.get(detail_path)).status_code == 401
        detail = await client.get(detail_path, headers=headers)
        assert detail.status_code == 200
        assert detail.headers["cache-control"] == "no-store"
        assert detail.json() == {
            "id": proposal_id, "status": "pending_review", "verification_status": None,
        }


async def test_proposal_validation_is_bounded_and_does_not_echo_input(monkeypatch):
    """无权限请求不读正文；不同数据错误不能泄露提案的文本。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", DSH)
    app = FastAPI()
    install_dsh_api(app, admin_token="")
    headers = {"Authorization": f"Bearer {DSH}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        reply = await client.post(DSH_PROPOSALS, content=b"invalid")
        assert reply.status_code == 401
        too_large = await client.post(DSH_PROPOSALS, headers=headers, content=b"x" * 8193)
        assert too_large.status_code == 413
        rejected = await client.post(
            DSH_PROPOSALS, headers=headers,
            json={"summary": "private-text", "command": "private-command"},
        )
        assert rejected.status_code == 422 and "private-" not in rejected.text
        assert (await client.get(DSH_PROPOSALS, headers=headers)).json() == {"items": []}
        assert (await client.post(ADMIN_PROPOSALS, json={"summary": "test"})).status_code == 404
        decision_path = f"{ADMIN_PROPOSALS}/{'0' * 32}/decision"
        assert (await client.post(decision_path, json={"decision": "accept"})).status_code == 404


@pytest.mark.parametrize(("decision", "status"), [("accept", "accepted"), ("reject", "rejected")])
async def test_only_admin_can_decide_and_dsh_can_read_result(monkeypatch, decision, status):
    """机器令牌不能批准提案；状态变更对两侧可见且不允许再次处置。"""
    monkeypatch.setenv("AGENT_BOT_DSH_API_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_API_TOKEN", DSH)
    app = FastAPI()
    install_dsh_api(app, admin_token=ADMIN)
    dsh = {"Authorization": f"Bearer {DSH}"}
    admin = {"Authorization": f"Bearer {ADMIN}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        pending = await client.post(DSH_PROPOSALS, headers=dsh, json={"summary": "检查重复消息"})
        item = pending.json()["proposal"]
        assert item["status"] == "pending_review"
        path = f"{ADMIN_PROPOSALS}/{item['id']}/decision"
        verification_path = f"{DSH_PROPOSALS}/{item['id']}{VERIFICATION_SUFFIX}"
        report = {"status": "passed", "summary": "隔离副本测试通过", "tests": "定向测试"}
        assert (await client.post(verification_path, headers=admin, json=report)).status_code == 401
        assert (await client.post(verification_path, headers=dsh, json=report)).status_code == 404
        assert (await client.get(ADMIN_PROPOSALS, headers=dsh)).status_code == 401
        bad = await client.post(path, headers=dsh, json={"decision": decision})
        assert bad.status_code == 401
        invalid = await client.post(path, headers=admin, json={
            "decision": decision, "command": "not-authorized",
        })
        assert invalid.status_code == 422 and "not-authorized" not in invalid.text
        too_large = await client.post(path, headers=admin, json={"note": "x" * 8192})
        assert too_large.status_code == 413
        assert (await client.get(ADMIN_PROPOSALS, headers=admin)).json() == {"items": [item]}
        decided = await client.post(
            path, headers=admin, json={"decision": decision, "note": "已审查"},
        )
        assert decided.status_code == 200
        result = decided.json()["proposal"]
        assert result["status"] == status and result["decided_at"]
        assert result["decision_note"] == "已审查"
        if decision == "accept":
            verification = await client.post(
                verification_path, headers=dsh, json=report,
            )
            assert verification.status_code == 200
            verified = verification.json()["proposal"]
            assert verified["verification"]["status"] == "passed"
            duplicate_verification = await client.post(
                verification_path, headers=dsh,
                json={"status": "passed", "summary": "再次提交"},
            )
            assert duplicate_verification.status_code == 404
            expected = verified
        else:
            rejected_verification = await client.post(
                verification_path, headers=dsh,
                json={"status": "passed", "summary": "不应验证被驳回提案"},
            )
            assert rejected_verification.status_code == 404
            expected = result
        duplicate = await client.post(path, headers=admin, json={"decision": decision})
        assert duplicate.status_code == 404
        assert (await client.get(DSH_PROPOSALS, headers=dsh)).json() == {"items": [expected]}
