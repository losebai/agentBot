"""验证 DSH 嵌入只在显式启用且宿主已配置管理密码时注册。"""

import httpx
import pytest
from fastapi import FastAPI

from agent_bot.static import install_static


@pytest.mark.parametrize(("enabled", "password_required", "origin", "expected"), [
    (None, True, "http://127.0.0.1:62438", 404),
    ("1", False, "http://127.0.0.1:62438", 404),
    ("1", True, "https://example.com:62438", 404),
    ("1", True, "http://127.0.0.1:62438", 200),
])
async def test_embed_entry_preserves_root(tmp_path, monkeypatch, enabled, password_required,
                                               origin, expected):
    """无效配置只关闭嵌入，不影响常规页面或设置跨域 API 权限。"""
    monkeypatch.delenv("AGENT_BOT_DSH_EMBED_ENABLED", raising=False)
    if enabled is not None:
        monkeypatch.setenv("AGENT_BOT_DSH_EMBED_ENABLED", enabled)
    monkeypatch.setenv("AGENT_BOT_DSH_EMBED_ORIGIN", origin)
    (tmp_path / "index.html").write_text("<html>taobot</html>", encoding="utf-8")
    app = FastAPI()
    install_static(app, tmp_path, dsh_embed_password_required=password_required)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        regular = await client.get("/")
        embedded = await client.get("/dsh/management")
    assert regular.status_code == 200
    assert "content-security-policy" not in regular.headers
    assert embedded.status_code == expected
    if expected == 200:
        assert embedded.text == regular.text
        assert embedded.headers["content-security-policy"] == f"frame-ancestors {origin}"
        assert embedded.headers["cache-control"] == "no-store"
        assert "access-control-allow-origin" not in embedded.headers


@pytest.mark.parametrize(("enabled", "origin", "status", "ancestors"), [
    (False, None, 404, None),
    (True, None, 200, "'none'"),
    (True, "http://127.0.0.1:62438", 200, "http://127.0.0.1:62438"),
])
async def test_review_page_only_exists_when_handoff_is_ready(
    tmp_path, monkeypatch, enabled, origin, status, ancestors,
):
    """审查页面与普通主页隔离，只能被显式登记的 DSH 来源嵌入。"""
    monkeypatch.delenv("AGENT_BOT_DSH_EMBED_ENABLED", raising=False)
    if origin is not None:
        monkeypatch.setenv("AGENT_BOT_DSH_EMBED_ENABLED", "1")
        monkeypatch.setenv("AGENT_BOT_DSH_EMBED_ORIGIN", origin)
    (tmp_path / "index.html").write_text("<html>taobot</html>", encoding="utf-8")
    app = FastAPI()
    install_static(app, tmp_path, dsh_review_enabled=enabled)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test",
    ) as client:
        reply = await client.get("/dsh/review")
        assert reply.status_code == status
        if ancestors is not None:
            assert reply.text == "<html>taobot</html>"
            assert reply.headers["content-security-policy"] == f"frame-ancestors {ancestors}"
            assert reply.headers["cache-control"] == "no-store"
        assert "content-security-policy" not in (await client.get("/")).headers
