"""QQ 插件仅能操作所属桌面 NapCat，沿用认证并拒绝跨站和远程控制。"""

import httpx
import pytest
from fastapi import FastAPI


@pytest.mark.asyncio
async def test_napcat_status_is_authenticated_and_read_only(admin_store, admin_runtime):
    """匿名请求失败；公开状态不含命令、文件或秘密。"""
    from agent_bot.admin.config import AdminConfig
    from agent_bot.admin.routes import install_admin

    app = FastAPI()
    install_admin(app, admin_store, admin_runtime,
                  AdminConfig(token="offline-admin-password"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test",
    ) as client:
        assert (await client.get("/api/v1/napcat/status")).status_code == 401
        headers = {"Authorization": "Bearer offline-admin-password"}
        response = await client.get("/api/v1/napcat/status", headers=headers)
        assert response.status_code == 200
        assert response.json() == {"mode": "external", "state": "not_started",
                                   "webui_ready": False, "error_code": None}
        assert (await client.post("/api/v1/napcat/status", headers=headers)).status_code == 405
        assert (await client.post("/api/v1/napcat/start", headers=headers)).status_code == 403


@pytest.mark.asyncio
async def test_plugin_start_and_login_use_only_owned_desktop_context(admin_store, admin_runtime):
    """命令没有路径或端口参数，登录请求只通知所属桌面窗口。"""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from agent_bot.admin.config import AdminConfig
    from agent_bot.admin.routes import install_admin
    from agent_bot.napcat.contracts import NapCatLogin, NapCatStatus
    from agent_bot.napcat.webui import WebUIError

    supervisor = SimpleNamespace(
        config=SimpleNamespace(app_enabled_plugins=["qqbot"], agent_bot_napcat_webui_port=6199),
        snapshot=Mock(return_value=NapCatStatus("managed", "running", True)),
        start=Mock(),
        login=Mock(return_value=NapCatLogin("waiting", "https://txz.qq.com/p?k=offline")),
    )
    login = Mock()
    app = FastAPI()
    app.state.napcat = supervisor
    app.state.napcat_backend_url = "http://127.0.0.1:8080/"
    app.state.napcat_open_login = login
    install_admin(app, admin_store, admin_runtime, AdminConfig(token="offline-admin"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),
                                 base_url="http://127.0.0.1:8080") as client:
        headers = {"Authorization": "Bearer offline-admin", "Origin": "http://127.0.0.1:8080"}
        assert (await client.post("/api/v1/napcat/start")).status_code == 401
        assert (await client.post("/api/v1/napcat/start", headers=headers | {
            "Origin": "https://foreign.example",
        })).status_code == 403
        assert not supervisor.start.called
        response = await client.post("/api/v1/napcat/start", headers=headers, json={})
        assert response.status_code == 200
        supervisor.start.assert_called_once_with("http://127.0.0.1:8080/", managed=True)
        plugin = await client.get("/api/v1/napcat/plugin", headers=headers)
        assert plugin.json()["webui_port"] == 6199
        response = await client.post("/api/v1/napcat/login", headers=headers, json={})
        assert response.status_code == 200
        assert response.json() == {
            "status": "waiting", "qr_code_url": "https://txz.qq.com/p?k=offline", "message": None,
        }
        assert response.headers["cache-control"] == "no-store"
        supervisor.login.assert_called_once_with(refresh=False)
        assert not login.called
        response = await client.post("/api/v1/napcat/login/refresh", headers=headers, json={})
        assert response.status_code == 200
        supervisor.login.assert_called_with(refresh=True)
        assert (await client.post("/api/v1/napcat/login", headers=headers | {
            "Origin": "https://foreign.example",
        })).status_code == 403
        response = await client.post("/api/v1/napcat/admin", headers=headers, json={})
        assert response.status_code == 200
        login.assert_called_once_with()
        supervisor.snapshot.return_value = NapCatStatus(
            "managed", "failed", False, "PROCESS_EXITED",
        )
        supervisor.login.side_effect = WebUIError("所属 NapCat 登录服务已停止。")
        response = await client.post("/api/v1/napcat/login", headers=headers, json={})
        assert response.status_code == 409
        response = await client.post("/api/v1/napcat/admin", headers=headers, json={})
        assert response.status_code == 409
        supervisor.config.app_enabled_plugins = []
        response = await client.post("/api/v1/napcat/start", headers=headers, json={})
        assert response.status_code == 409
        assert supervisor.start.call_count == 1


@pytest.mark.asyncio
async def test_plain_service_and_remote_client_cannot_control_processes(admin_store, admin_runtime):
    """普通 CLI 没有托管控制上下文，远程访问不能调用本机窗口能力。"""
    from agent_bot.admin.config import AdminConfig
    from agent_bot.admin.routes import install_admin

    app = FastAPI()
    install_admin(app, admin_store, admin_runtime, AdminConfig())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),
                                 base_url="http://127.0.0.1:8080") as client:
        response = await client.get("/api/v1/napcat/plugin")
        assert response.json()["available"] is False
        assert (await client.post("/api/v1/napcat/start", json={}, headers={
            "Origin": "http://127.0.0.1:8080",
        })).status_code == 409
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app, client=("192.0.2.1", 123)),
                                 base_url="http://127.0.0.1:8080") as client:
        assert (await client.post("/api/v1/napcat/start", json={}, headers={
            "Origin": "http://127.0.0.1:8080",
        })).status_code == 403


@pytest.mark.asyncio
async def test_empty_account_manager_keeps_legacy_single_account_api(
    admin_store, admin_runtime, tmp_path,
):
    """没有登记多账号时仍返回旧单实例协议，启动入口不被空列表页面接管。"""
    from unittest.mock import Mock

    from agent_bot.admin.config import AdminConfig
    from agent_bot.admin.routes import install_admin
    from agent_bot.napcat.supervisor import NapCatAccountManager

    manager = NapCatAccountManager(tmp_path, admin_runtime.config)
    manager.start = Mock()
    app = FastAPI()
    app.state.napcat = manager
    app.state.napcat_backend_url = "http://127.0.0.1:8080/"
    install_admin(app, admin_store, admin_runtime, AdminConfig(token="offline-admin"))
    headers = {"Authorization": "Bearer offline-admin", "Origin": "http://127.0.0.1:8080"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8080",
    ) as client:
        plugin = await client.get("/api/v1/napcat/plugin", headers=headers)
        assert plugin.status_code == 200
        assert plugin.json()["accounts"] is None
        started = await client.post("/api/v1/napcat/start", headers=headers, json={})
        assert started.status_code == 200
        manager.start.assert_called_once_with("http://127.0.0.1:8080/", managed=True)


@pytest.mark.asyncio
async def test_multi_account_management_allocates_ports_and_requires_local_same_origin(
    admin_store, admin_runtime, tmp_path,
):
    """总管理可登记多个 QQ；启动和扫码写操作拒绝跨站来源且不接受端口。"""
    from unittest.mock import Mock

    from agent_bot.admin.config import AdminConfig
    from agent_bot.admin.routes import install_admin
    from agent_bot.napcat.contracts import NapCatLogin
    from agent_bot.napcat.supervisor import NapCatAccountManager
    from agent_bot.startup_settings import StartupSettingsStore
    from agent_bot.static_config import STATIC_SETTING_NAMES

    manager = NapCatAccountManager(tmp_path, admin_runtime.config)
    (tmp_path / ".env").write_text(
        "ONEBOT_V11_ACCESS_TOKEN="
        + admin_runtime.config.onebot_v11_access_token.get_secret_value()
        + "\nCHAT_SESSION_SECRET="
        + admin_runtime.config.chat_session_secret.get_secret_value() + "\n",
        encoding="utf-8",
    )
    manager.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    admin_runtime.startup_settings_store = manager.startup
    app = FastAPI()
    app.state.napcat = manager
    app.state.napcat_backend_url = "http://127.0.0.1:8080/"
    install_admin(app, admin_store, admin_runtime, AdminConfig(token="offline-admin"))
    headers = {"Authorization": "Bearer offline-admin", "Origin": "http://127.0.0.1:8080"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8080",
    ) as client:
        first = await client.post("/api/v1/napcat/accounts", headers=headers,
                                  json={"account_id": "12345678", "name": "工作号",
                                        "startup_revision": manager.startup.read().revision})
        second = await client.post("/api/v1/napcat/accounts", headers=headers,
                                   json={"account_id": "23456789", "name": "客服号",
                                         "startup_revision": manager.startup.read().revision})
        assert first.status_code == 201
        assert second.status_code == 201
        assert first.json()["port"] + 1 == second.json()["port"]
        assert "directory" not in first.text and "command" not in first.text
        assert (tmp_path / "data/napcat/accounts.json").is_file()
        plugin = await client.get("/api/v1/napcat/plugin", headers=headers)
        assert [item["account_id"] for item in plugin.json()["accounts"]] == [
            "12345678", "23456789",
        ]

        duplicate = await client.post("/api/v1/napcat/accounts", headers=headers,
                                      json={"account_id": "12345678", "name": "重复",
                                            "startup_revision": manager.startup.read().revision})
        assert duplicate.status_code == 422
        invalid = await client.post("/api/v1/napcat/accounts", headers=headers,
                                    json={"account_id": "1234", "name": "错误"})
        assert invalid.status_code == 422
        invalid_secret = "invalid-header-token-at-least-32-characters\n"
        invalid = await client.post("/api/v1/napcat/accounts", headers=headers, json={
            "account_id": "34567890", "name": "错误密钥",
            "websocket_token": invalid_secret,
            "startup_revision": manager.startup.read().revision,
        })
        assert invalid.status_code == 422
        assert "invalid-header-token" not in invalid.text
        old_revision = manager.startup.read().revision
        new_token = "offline-new-account-token-at-least-32-characters"
        updated = await client.patch("/api/v1/napcat/accounts/12345678/token", headers=headers,
                                     json={"websocket_token": new_token,
                                           "startup_revision": old_revision})
        assert updated.status_code == 200
        assert updated.json()["websocket_token_is_set"]
        assert updated.json()["websocket_token_restart_required"]
        assert new_token not in updated.text
        assert new_token not in (await client.get("/api/v1/napcat/accounts", headers=headers)).text
        settings = await client.get("/api/v1/settings", headers=headers)
        assert new_token not in settings.text
        assert "onebot_v11_account_tokens" not in {
            item["name"] for item in settings.json()["fields"]
        }
        forbidden_map = await client.patch("/api/v1/settings", headers=headers, json={
            "expected_revision": settings.json()["database_revision"],
            "startup_revision": manager.startup.read().revision,
            "values": {"onebot_v11_account_tokens": {"12345678": new_token}},
        })
        assert forbidden_map.status_code == 422
        assert new_token not in forbidden_map.text
        stale = await client.patch("/api/v1/napcat/accounts/23456789/token", headers=headers,
                                   json={"websocket_token": "another-token-at-least-32-characters",
                                         "startup_revision": old_revision})
        assert stale.status_code == 409
        assert (await client.patch("/api/v1/napcat/accounts/12345678/token", headers=headers | {
            "Origin": "https://foreign.example",
        }, json={"websocket_token": new_token,
                 "startup_revision": manager.startup.read().revision})).status_code == 403

        address_a = "ws://localhost:8080/onebot/v11/accounts/12345678/ws"
        address_b = manager.accounts()[1]["websocket_url"]
        connection_revision = manager.startup.read().revision
        changed = await client.patch("/api/v1/napcat/accounts/12345678/connection", headers=headers,
                                     json={"websocket_url": address_a, "websocket_token": "",
                                           "startup_revision": connection_revision})
        assert changed.status_code == 200
        assert changed.json()["websocket_url"] == address_a
        assert changed.json()["connection_restart_required"]
        assert "access_token" not in changed.json() and new_token not in changed.text
        assert manager._configured_connections()["12345678"].access_token.get_secret_value() == (
            new_token
        )
        assert manager.accounts()[1]["websocket_url"] == address_b
        conflict = await client.patch(
            "/api/v1/napcat/accounts/23456789/connection", headers=headers,
            json={"websocket_url": address_b, "startup_revision": connection_revision},
        )
        assert conflict.status_code == 409
        wrong_path = await client.patch("/api/v1/napcat/accounts/12345678/connection",
                                        headers=headers, json={
                                            "websocket_url": address_b,
                                            "startup_revision": manager.startup.read().revision,
                                        })
        assert wrong_path.status_code == 422
        cross_site = await client.patch("/api/v1/napcat/accounts/12345678/connection",
                                        headers=headers | {"Origin": "https://foreign.example"},
                                        json={"websocket_url": address_a,
                                              "startup_revision": manager.startup.read().revision})
        assert cross_site.status_code == 403
        assert manager.accounts()[0]["websocket_url"] == address_a

        manager.start_account = Mock(return_value=manager.accounts()[0])
        started = await client.post("/api/v1/napcat/accounts/12345678/start",
                                    headers=headers)
        assert started.status_code == 200
        manager.start_account.assert_called_once_with(
            "12345678", "http://127.0.0.1:8080/",
        )
        with_port = await client.post("/api/v1/napcat/accounts/12345678/start",
                                      headers=headers, json={"port": 7000})
        assert with_port.status_code == 200
        assert manager.start_account.call_args_list[-1].args == (
            "12345678", "http://127.0.0.1:8080/",
        )
        cross_site = await client.post("/api/v1/napcat/accounts/12345678/start",
                                       headers=headers | {"Origin": "https://foreign.example"})
        assert cross_site.status_code == 403
        assert manager.start_account.call_count == 2

        manager.login_account = Mock(return_value=NapCatLogin(
            "waiting", "https://txz.qq.com/p?k=offline",
        ))
        login = await client.post("/api/v1/napcat/accounts/12345678/login", headers=headers)
        assert login.status_code == 200
        assert login.headers["cache-control"] == "no-store"
        assert login.json()["status"] == "waiting"
        manager.login_account.assert_called_once_with("12345678", refresh=False)


@pytest.mark.asyncio
async def test_scan_api_generates_forward_config_and_rejects_cross_origin_or_custom_targets(
    admin_store, admin_runtime, tmp_path,
):
    """扫码 API 只接受账号和文件版本，跨站操作或网页指定目标均不能改写配置。"""
    from agent_bot.admin.config import AdminConfig
    from agent_bot.admin.routes import install_admin
    from agent_bot.napcat.supervisor import NapCatAccountManager
    from agent_bot.startup_settings import StartupSettingsStore
    from agent_bot.static_config import STATIC_SETTING_NAMES

    (tmp_path / ".env").write_text(
        "ONEBOT_V11_ACCESS_TOKEN="
        + admin_runtime.config.onebot_v11_access_token.get_secret_value()
        + "\nCHAT_SESSION_SECRET="
        + admin_runtime.config.chat_session_secret.get_secret_value() + "\n",
        encoding="utf-8",
    )
    scan_manager = NapCatAccountManager(tmp_path, admin_runtime.config)
    scan_manager.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    QQ_A, QQ_B = "12345678", "23456789"
    TOKEN = "offline-scan-account-token-at-least-32-characters"
    app = FastAPI()
    app.state.napcat = scan_manager
    app.state.napcat_backend_url = "http://127.0.0.1:8080/"
    install_admin(app, admin_store, admin_runtime, AdminConfig(token="offline-admin"))
    headers = {"Authorization": "Bearer offline-admin", "Origin": "http://127.0.0.1:8080"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8080",
    ) as client:
        response = await client.post("/api/v1/napcat/accounts", headers=headers, json={
            "account_id": QQ_A, "name": "工作号",
            "startup_revision": scan_manager.startup.read().revision,
        })
        assert response.status_code == 201
        assert response.json()["connection_mode"] == "forward_ws"
        assert response.json()["scan_login"]
        scan_manager.create_account(QQ_B, "客服号", TOKEN, scan_manager.startup.read().revision)
        original = scan_manager.startup.read().revision
        path = f"/api/v1/napcat/accounts/{QQ_B}/scan"
        assert (await client.post(path, headers=headers | {"Origin": "https://foreign.invalid"},
                                  json={"startup_revision": original})).status_code == 403
        assert (await client.post(path, headers=headers, json={
            "startup_revision": original, "websocket_url": "ws://foreign.invalid/",
        })).status_code == 422
        assert scan_manager.startup.read().revision == original
        response = await client.post(path, headers=headers, json={"startup_revision": original})
        assert response.status_code == 200 and response.json()["scan_login"]
        secret = scan_manager._configured_connections()[QQ_B].access_token.get_secret_value()
        assert secret not in response.text

@pytest.mark.asyncio
async def test_account_profile_delete_and_relogin_enforce_local_versioned_management(
    admin_store, admin_runtime, tmp_path,
):
    """卡片操作校验同源与文件版本，删除失配不能破坏账号，秘密永不回填。"""
    from unittest.mock import Mock

    from agent_bot.admin.config import AdminConfig
    from agent_bot.admin.routes import install_admin
    from agent_bot.napcat.supervisor import NapCatAccountManager
    from agent_bot.startup_settings import StartupSettingsStore
    from agent_bot.static_config import STATIC_SETTING_NAMES

    (tmp_path / ".env").write_text(
        "ONEBOT_V11_ACCESS_TOKEN="
        + admin_runtime.config.onebot_v11_access_token.get_secret_value()
        + "\nCHAT_SESSION_SECRET="
        + admin_runtime.config.chat_session_secret.get_secret_value() + "\n",
        encoding="utf-8",
    )
    manager = NapCatAccountManager(tmp_path, admin_runtime.config)
    manager.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    manager.create_scan_account("12345678", "工作号", manager.startup.read().revision)
    app = FastAPI()
    app.state.napcat = manager
    app.state.napcat_backend_url = "http://127.0.0.1:8080/"
    install_admin(app, admin_store, admin_runtime, AdminConfig(token="offline-admin"))
    headers = {"Authorization": "Bearer offline-admin", "Origin": "http://127.0.0.1:8080"}
    path = "/api/v1/napcat/accounts/12345678"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8080",
    ) as client:
        revision = manager.startup.read().revision
        before = manager.accounts()[0]
        secret = "offline-new-profile-token-at-least-32-characters"
        body = {"startup_revision": revision, "name": "客服", "websocket_token": secret}
        assert (await client.patch(path, headers=headers | {
            "Origin": "https://foreign.invalid",
        }, json=body)).status_code == 403
        assert (await client.patch(path, json=body)).status_code == 401
        result = await client.patch(path, headers=headers, json=body)
        assert result.status_code == 200 and result.json()["name"] == "客服"
        assert result.json()["connection_mode"] == "forward_ws"
        assert result.json()["websocket_url"] == before["websocket_url"]
        assert secret not in result.text
        rejected = await client.patch(path, headers=headers, json={
            "startup_revision": manager.startup.read().revision, "mode": "reverse_ws",
        })
        assert rejected.status_code == 422
        rejected = await client.post("/api/v1/napcat/accounts", headers=headers, json={
            "account_id": "23456789", "startup_revision": manager.startup.read().revision,
            "mode": "http", "api_root": "https://remote.invalid/",
        })
        assert rejected.status_code == 422
        stale = await client.request("DELETE", path, headers=headers,
                                     json={"startup_revision": revision})
        assert stale.status_code == 409 and len(manager.accounts()) == 1
        denied = await client.request("DELETE", path, headers=headers | {
            "Origin": "https://foreign.invalid",
        }, json={"startup_revision": manager.startup.read().revision})
        assert denied.status_code == 403
        manager.relogin_account = Mock(return_value=manager.accounts()[0])
        result = await client.post(path + "/relogin", headers=headers, json={})
        assert result.status_code == 200
        manager.relogin_account.assert_called_once_with("12345678", "http://127.0.0.1:8080/")
        result = await client.request("DELETE", path, headers=headers,
                                      json={"startup_revision": manager.startup.read().revision})
        assert result.status_code == 200 and result.json()["deleted"]
        assert manager.accounts() == [] and manager._configured_connections() == {}
