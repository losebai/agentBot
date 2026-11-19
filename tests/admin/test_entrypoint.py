"""Validate CLI dispatch and safe failure before a real bot process is started."""

import subprocess
import sys
from unittest.mock import Mock

import pytest


def test_help_does_not_load_database_or_start_bot(capsys):
    from agent_bot.__main__ import main

    assert main(["--help"]) == 0
    assert "taobot" in capsys.readouterr().out


def test_settings_command_uses_existing_offline_cli(monkeypatch):
    from agent_bot import config_cli
    from agent_bot.__main__ import main

    command = Mock(return_value=0)
    monkeypatch.setattr(config_cli, "run", command)
    assert main(["settings", "list"]) == 0
    command.assert_called_once_with(["list"])


@pytest.mark.parametrize("command", ["database", "db"])
def test_database_command_alias_uses_same_offline_upgrade(monkeypatch, command):
    """正式命令与已公布的db别名都进入同一升级器，不启动服务或初始化数据库。"""
    from agent_bot import database_cli
    from agent_bot.__main__ import main

    upgrade = Mock(return_value=0)
    start = Mock(side_effect=AssertionError("不能启动服务"))
    monkeypatch.setattr(database_cli, "run", upgrade)
    monkeypatch.setattr("agent_bot.__main__.start_service", start)
    assert main([command, "upgrade"]) == 0
    upgrade.assert_called_once_with(["upgrade"])
    start.assert_not_called()


def test_unknown_command_does_not_start_service(capsys):
    """未知命令错误列出数据库入口，与帮助使用同一命令清单。"""
    from agent_bot.__main__ import main

    with pytest.raises(SystemExit) as caught:
        main(["unknown-command"])
    assert main(["--help"]) == 0
    assert str(caught.value) in capsys.readouterr().out
    assert "database (db) init/upgrade" in str(caught.value)


def test_invalid_admin_password_fails_before_database(monkeypatch, capsys):
    """无效管理员密码时给出操作提示，并在数据库访问前返回失败。"""
    from agent_bot.__main__ import main
    from agent_bot.admin.config import AdminConfig

    monkeypatch.setattr(AdminConfig, "from_environment", Mock(side_effect=ValueError("invalid")))
    assert main([]) == 1
    assert "AGENT_BOT_ADMIN_TOKEN" in capsys.readouterr().out


def test_non_fastapi_driver_is_rejected(admin_runtime):
    from agent_bot.admin.config import AdminConfig
    from agent_bot.application import create_application
    from agent_bot.settings import VersionedSettings

    config = admin_runtime.config.model_copy(update={"driver": "~none"})
    with pytest.raises(ValueError, match="FastAPI"):
        create_application(VersionedSettings(config, 1), AdminConfig(token="x" * 48))


@pytest.mark.parametrize("entrypoint", ["taobot", "chat"])
def test_forward_ws_requires_client_driver_before_adapter_registration(
    monkeypatch, admin_runtime, admin_store, entrypoint,
):
    """正向地址存在时缺客户端驱动必须明确失败，不能忽略地址后继续运行。"""
    from types import SimpleNamespace

    import nonebot
    from fastapi import FastAPI

    from agent_bot import bot_cli
    from agent_bot.admin.config import AdminConfig
    from agent_bot.application import create_application
    from agent_bot.plugin import application as plugin
    from agent_bot.settings import VersionedSettings

    config = admin_runtime.config.model_copy(update={
        "driver": "~fastapi", "onebot_v11_ws_urls": {"ws://onebot.test:3001/"},
    })
    driver = SimpleNamespace(
        config=SimpleNamespace(), register_adapter=Mock(), server_app=FastAPI(),
    )
    monkeypatch.setattr(nonebot, "init", Mock())
    monkeypatch.setattr(nonebot, "get_driver", lambda: driver)
    monkeypatch.setattr(nonebot, "load_plugin", lambda _: object())
    monkeypatch.setattr(nonebot, "run", Mock())
    monkeypatch.setattr(plugin, "get_settings_store", lambda: admin_store)
    monkeypatch.setattr(bot_cli, "load_startup_settings", lambda: VersionedSettings(config, 1))

    with pytest.raises(ValueError, match=r"DRIVER=.*websockets"):
        if entrypoint == "chat":
            bot_cli.run_bot()
        else:
            create_application(VersionedSettings(config, 1), AdminConfig(token="x" * 48))

    driver.register_adapter.assert_not_called()


def test_application_import_does_not_initialize_plugin_or_open_database():
    """A clean process must be able to import the application before NoneBot initialization."""
    code = (
        "try:\n import agent_bot.application\n"
        "except Exception as error:\n print(type(error).__name__); raise SystemExit(1)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, (
        f"Application import caused startup side effects: {result.stdout}"
    )


async def test_application_assembles_management_and_preserves_existing_routes(
    monkeypatch, admin_store, admin_runtime, tmp_path,
):
    """真实 Web 装配管理账号但不启用扫码，启动快照只读取临时配置文件。"""
    from types import SimpleNamespace

    import httpx
    import nonebot
    from fastapi import FastAPI

    from agent_bot.admin.config import AdminConfig
    from agent_bot.application import create_application
    from agent_bot.plugin import application as plugin
    from agent_bot.settings import VersionedSettings

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        f"ONEBOT_V11_ACCESS_TOKEN={admin_runtime.config.onebot_v11_access_token.get_secret_value()}\n"
        f"CHAT_SESSION_SECRET={admin_runtime.config.chat_session_secret.get_secret_value()}\n",
        encoding="utf-8",
    )
    app = FastAPI()

    @app.get("/existing-route")
    async def original():
        return {"preserved": True}

    driver = SimpleNamespace(config=SimpleNamespace(), server_app=app, register_adapter=Mock(),
                             on_startup=Mock(), on_shutdown=Mock())
    monkeypatch.setattr(nonebot, "init", Mock())
    monkeypatch.setattr(nonebot, "get_driver", lambda: driver)
    monkeypatch.setattr(nonebot, "load_plugin", lambda _: object())
    monkeypatch.setattr(plugin, "get_settings_store", lambda: admin_store)
    # 公共存储由宿主注入，装配测试不能读取开发者的数据库或旧 QQ 全局资源。
    from agent_bot.core import application as core_application

    admin_runtime.settings_store = admin_store
    monkeypatch.setattr(core_application, "ApplicationRuntime", lambda _: admin_runtime)
    from agent_bot.plugins.qqbot.plugin import QQBotPlugin

    monkeypatch.setattr(QQBotPlugin, "_load_module", lambda _: Mock())
    token = "offline-admin-token-longer-than-thirty-two-characters"
    result = create_application(
        VersionedSettings(admin_runtime.config, 1), AdminConfig(token=token)
    )
    assert result is app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline.test"
    ) as client:
        assert (await client.get("/existing-route")).json() == {"preserved": True}
        assert (await client.get("/health/live")).status_code == 200
        response = await client.get(
            "/api/v1/settings", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200
        assert "offline-ai-secret" not in response.text
        qq = await client.get("/api/v1/napcat/plugin", headers={"Authorization": f"Bearer {token}"})
        assert qq.status_code == 200
        assert qq.json()["accounts"] == []
        assert qq.json()["plugin_enabled"] and not qq.json()["available"]
        assert not qq.json()["connection_read_only"]
