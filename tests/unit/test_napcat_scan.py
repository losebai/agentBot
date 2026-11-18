"""离线验证扫码账号自动配置本机正向 WS，登录和连接过程不访问真实 QQ。"""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit

import pytest
from nonebot.adapters.onebot.v11 import Bot

from agent_bot.bootstrap import load_static_config
from agent_bot.config import RuntimeConfig
from agent_bot.integrations.onebot.adapter import AccountTokenAdapter
from agent_bot.napcat.configuration import ConfigurationError, configure_instance
from agent_bot.napcat.payload import load_payload
from agent_bot.napcat.supervisor import NapCatAccountManager, NapCatSupervisor
from agent_bot.onebot_config import OneBotAccountConnection, default_account_ws_url
from agent_bot.startup_settings import StartupSettingsConflictError, StartupSettingsStore
from agent_bot.static_config import STATIC_SETTING_NAMES
from napcat_fakes import make_payload

QQ_A, QQ_B = "12345678", "23456789"
TOKEN = "offline-scan-account-token-at-least-32-characters"


@pytest.fixture
def scan_manager(tmp_path):
    """只使用独立启动文件和临时元数据，不启动程序或初始化业务数据库。"""
    (tmp_path / ".env").write_text(
        "ONEBOT_V11_ACCESS_TOKEN=offline-global-token-at-least-32-characters\n"
        "CHAT_SESSION_SECRET=offline-session-key-at-least-32-characters\n",
        encoding="utf-8",
    )
    config = RuntimeConfig.model_validate(load_static_config(
        env_file=str(tmp_path / ".env"),
    ).model_dump())
    manager = NapCatAccountManager(tmp_path, config)
    manager.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    return manager


def test_scan_accounts_generate_distinct_forward_targets_without_hot_switch(scan_manager, tmp_path):
    """QQ 和备注足以生成独立端口与密钥，只有重启后才进入活动连接。"""
    first = scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    second = scan_manager.create_scan_account(QQ_B, "客服号", scan_manager.startup.read().revision)
    saved = scan_manager._configured_connections()
    assert first["scan_login"] and second["scan_login"]
    assert first["connection_restart_required"] and second["connection_restart_required"]
    assert scan_manager.active_connections() == {}
    ports = {urlsplit(item.websocket_url).port for item in saved.values()}
    assert len(ports) == 2
    assert not ports.intersection({first["port"], second["port"], scan_manager.config.port})
    for item in saved.values():
        assert item.mode == "forward_ws"
        assert urlsplit(item.websocket_url).hostname == "127.0.0.1"
    assert saved[QQ_A].access_token != saved[QQ_B].access_token
    metadata = scan_manager.account_file.read_text(encoding="utf-8")
    assert saved[QQ_A].access_token.get_secret_value() not in metadata
    restarted = NapCatAccountManager(tmp_path, RuntimeConfig.model_validate(load_static_config(
        env_file=str(tmp_path / ".env"),
    ).model_dump()))
    assert restarted.active_connections() == saved
    assert all(item["scan_login"] for item in restarted.accounts())
    assert all(not item["connection_restart_required"] for item in restarted.accounts())
    instance = Mock()
    restarted._instance = Mock(return_value=instance)
    restarted.start_account(QQ_A, "http://127.0.0.1:8080/")
    instance.start.assert_called_once_with("http://127.0.0.1:8080/", managed=True)


def test_scan_setup_explicitly_replaces_reverse_target_and_preserves_token(scan_manager):
    """旧账号点击准备才改为正向 WS，保持本账号密钥和其他 QQ 配置。"""
    scan_manager.create_account(QQ_A, "工作号", TOKEN, scan_manager.startup.read().revision)
    scan_manager.create_account(
        QQ_B, "客服号", TOKEN + "other", scan_manager.startup.read().revision,
    )
    before = scan_manager._configured_connections()
    revision = scan_manager.startup.read().revision
    with pytest.raises(StartupSettingsConflictError):
        scan_manager.prepare_scan_account(QQ_A, "0" * 64)
    result = scan_manager.prepare_scan_account(QQ_A, revision)
    saved = scan_manager._configured_connections()
    assert result["scan_login"] and result["connection_restart_required"]
    assert saved[QQ_A].mode == "forward_ws"
    assert saved[QQ_A].access_token == before[QQ_A].access_token
    assert saved[QQ_B] == before[QQ_B]


def test_scan_setup_rolls_back_file_and_metadata_on_save_failure(scan_manager, monkeypatch):
    """账号标记保存失败时还原启动文件，不能留下半完成的正向接入配置。"""
    scan_manager.create_account(QQ_A, "工作号", TOKEN, scan_manager.startup.read().revision)
    original = scan_manager.startup.read().revision
    previous = dict(scan_manager._record(QQ_A))

    def fail_save():
        """仅模拟临时账号文件写入失败。"""
        raise OSError("offline metadata save failed")

    monkeypatch.setattr(scan_manager, "_save_accounts", fail_save)
    with pytest.raises(ConfigurationError):
        scan_manager.prepare_scan_account(QQ_A, original)
    assert scan_manager.startup.read().revision == original
    assert scan_manager._record(QQ_A) == previous


def test_scan_configuration_replaces_owned_reverse_client_with_local_ws_server(tmp_path):
    """重用登录资料时只替换本程序的网络配置，正向服务仅监听回环地址。"""
    payload = load_payload(make_payload(tmp_path / "runtime/napcat"))
    config = RuntimeConfig(
        onebot_v11_access_token=TOKEN + "global", chat_session_secret=TOKEN + "session",
    )
    instance = tmp_path / "data/napcat/accounts" / QQ_A
    reverse = OneBotAccountConnection(
        websocket_url=default_account_ws_url("127.0.0.1", 8080, QQ_A), access_token=TOKEN,
    )
    configure_instance(tmp_path, payload, config, "http://127.0.0.1:8080/",
                       instance_directory=instance, account_id=QQ_A, connection=reverse)
    forward = OneBotAccountConnection(mode="forward_ws", websocket_url="ws://127.0.0.1:3001/",
                                     access_token=TOKEN)
    configure_instance(tmp_path, payload, config, "http://127.0.0.1:8080/",
                       instance_directory=instance, account_id=QQ_A, connection=forward)
    network = json.loads((instance / "config/onebot11.json").read_text())["network"]
    assert network["websocketClients"] == []
    server, = network["websocketServers"]
    assert server["host"] == "127.0.0.1" and server["port"] == 3001
    assert server["token"] == TOKEN and server["enable"]
    assert server["messagePostFormat"] == "array" and server["enableForcePushEvent"]


@pytest.mark.asyncio
async def test_generated_forward_connection_connects_after_scan_and_releases_on_exit(
    scan_manager, tmp_path, monkeypatch,
):
    """同一自动配置用于 NapCat 服务和后端客户端，扫码就绪后无需再手工指定目标。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    connection = scan_manager._configured_connections()[QQ_A]
    payload = load_payload(make_payload(tmp_path / "runtime/napcat"))
    instance = tmp_path / "data/napcat/accounts" / QQ_A
    configure_instance(tmp_path, payload, scan_manager.config, "http://127.0.0.1:8080/",
                       instance_directory=instance, account_id=QQ_A, connection=connection)
    server, = json.loads((instance / "config/onebot11.json").read_text())["network"][
        "websocketServers"
    ]
    adapter = AccountTokenAdapter(Mock(), accounts={QQ_A: connection})
    authenticated = []
    logged_in = False
    socket = SimpleNamespace(receive=AsyncMock(side_effect=[json.dumps({
        "post_type": "meta_event", "meta_event_type": "lifecycle", "sub_type": "connect",
        "self_id": int(QQ_A), "time": 1,
    }), asyncio.CancelledError()]), close=AsyncMock())

    @asynccontextmanager
    async def websocket(request):
        """模拟扫码前不可用、扫码完成后发送正确 QQ 的生命周期。"""
        assert request.url.port == server["port"]
        assert request.headers["authorization"] == "Bearer " + server["token"]
        if not logged_in:
            raise ConnectionRefusedError("offline waiting for scan")
        authenticated.append(request.headers["x-self-id"])
        yield socket

    async def confirm_scan(_delay):
        """不等待真实时间，以确认扫码模拟服务开放正向 WS。"""
        nonlocal logged_in
        logged_in = True

    monkeypatch.setattr(adapter, "websocket", websocket)
    monkeypatch.setattr(asyncio, "sleep", confirm_scan)
    monkeypatch.setattr(Bot, "handle_event", AsyncMock())
    with pytest.raises(asyncio.CancelledError):
        await adapter._forward_account_ws(QQ_A, connection)
    await asyncio.gather(*adapter.tasks)
    assert authenticated == [QQ_A]
    assert not adapter.bots and not adapter.connections

def test_profile_update_only_merges_edited_fields_and_rejects_conflicting_ports(scan_manager):
    """备注草稿不能覆盖另一窗口已保存的地址，目标端口不可与其他 QQ 重复。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    scan_manager.create_scan_account(QQ_B, "客服号", scan_manager.startup.read().revision)
    before = scan_manager._configured_connections()
    revision = scan_manager.startup.read().revision
    result = scan_manager.update_account_profile(QQ_A, {"name": "新工作号"}, revision)
    assert result["name"] == "新工作号" and result["scan_login"]
    assert scan_manager._configured_connections() == before
    with pytest.raises(ConfigurationError):
        scan_manager.update_account_profile(QQ_A, {
            "websocket_url": before[QQ_B].websocket_url,
        }, scan_manager.startup.read().revision)
    with pytest.raises(ConfigurationError):
        scan_manager.update_account_profile(QQ_A, {
            "websocket_url": "ws://remote.invalid:3001/",
        }, scan_manager.startup.read().revision)
    assert scan_manager._configured_connections() == before


def test_profile_save_failure_rolls_back_name_connection_and_startup_file(
    scan_manager, monkeypatch,
):
    """元数据保存失败必须恢复新密钥和备注，其他账号配置不受影响。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    revision = scan_manager.startup.read().revision
    previous = scan_manager.accounts()

    def fail_save():
        """模拟账号清单权限故障。"""
        raise OSError("offline metadata save failed")

    monkeypatch.setattr(scan_manager, "_save_accounts", fail_save)
    with pytest.raises(ConfigurationError):
        scan_manager.update_account_profile(QQ_A, {
            "name": "未保存备注", "websocket_token": TOKEN,
        }, revision)
    assert scan_manager.startup.read().revision == revision
    assert scan_manager.accounts() == previous


def test_delete_removes_both_maps_and_account_without_restoring_after_restart(
    scan_manager, tmp_path,
):
    """账号旧 Token 映射也要删除，否则重启后会重新补出已删除的 QQ。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    scan_manager.create_scan_account(QQ_B, "客服号", scan_manager.startup.read().revision)
    with scan_manager.startup.edit({"onebot_v11_account_tokens": {QQ_A: TOKEN}},
                                   expected_revision=scan_manager.startup.read().revision):
        pass
    previous = scan_manager._configured_connections()[QQ_B]
    revision = scan_manager.startup.read().revision
    instance = Mock()
    scan_manager._instances[QQ_A] = instance
    with pytest.raises(StartupSettingsConflictError):
        scan_manager.delete_account(QQ_A, "0" * 64)
    instance.stop.assert_not_called()
    scan_manager.delete_account(QQ_A, revision)
    instance.stop.assert_called_once_with()
    assert [item["account_id"] for item in scan_manager.accounts()] == [QQ_B]
    assert scan_manager._configured_connections() == {QQ_B: previous}
    config = RuntimeConfig.model_validate(load_static_config(
        env_file=str(tmp_path / ".env"),
    ).model_dump())
    assert QQ_A not in config.onebot_v11_account_tokens
    restarted = NapCatAccountManager(tmp_path, config)
    assert [item["account_id"] for item in restarted.accounts()] == [QQ_B]
    assert restarted.active_connections() == {QQ_B: previous}


def test_delete_metadata_failure_restores_file_and_account(scan_manager, monkeypatch):
    """删除保存失败恢复整个账号清单和启动文件，不误删其他 QQ。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    before = scan_manager.accounts()
    revision = scan_manager.startup.read().revision

    def fail_save():
        """模拟账号清单写入失败。"""
        raise OSError("offline metadata save failed")

    monkeypatch.setattr(scan_manager, "_save_accounts", fail_save)
    with pytest.raises(ConfigurationError):
        scan_manager.delete_account(QQ_A, revision)
    assert scan_manager.startup.read().revision == revision
    assert scan_manager.accounts() == before


def test_relogin_replaces_stopped_instance_before_backend_restart(scan_manager):
    """新增账号尚未激活机器人连接时，也能重建本号进程完成扫码。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    old = Mock()
    scan_manager._instances[QQ_A] = old
    scan_manager.start_account = Mock(return_value=scan_manager.accounts()[0])
    scan_manager.relogin_account(QQ_A, "http://127.0.0.1:8080/")
    old.stop.assert_called_once_with()
    assert QQ_A not in scan_manager._instances
    scan_manager.start_account.assert_called_once_with(QQ_A, "http://127.0.0.1:8080/")


def test_scan_start_clears_saved_quick_login_but_preserves_profile(tmp_path):
    """新增及重登必须生成二维码；不能使用资料目录中记住的快速登录账号。"""
    payload = load_payload(make_payload(tmp_path / "runtime/napcat"))
    config = RuntimeConfig(
        onebot_v11_access_token=TOKEN + "global", chat_session_secret=TOKEN + "session",
    )
    instance = tmp_path / "data/napcat/accounts" / QQ_A
    (instance / "config").mkdir(parents=True)
    (instance / "config/webui.json").write_text(json.dumps({"autoLoginAccount": QQ_A}))
    forward = OneBotAccountConnection(mode="forward_ws", websocket_url="ws://127.0.0.1:3001/",
                                     access_token=TOKEN)
    launch = configure_instance(tmp_path, payload, config, "http://127.0.0.1:8080/",
                                instance_directory=instance, account_id=QQ_A,
                                connection=forward, force_scan=True)
    assert "-q" not in launch.command
    assert json.loads((instance / "config/webui.json").read_text())["autoLoginAccount"] == ""
    assert (instance / "qq").is_dir()


def test_new_scan_account_starts_login_before_connection_activation(scan_manager, monkeypatch):
    """新号可直接启动自己的登录服务，不必等机器人连接的启动快照更新。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    saved = scan_manager._configured_connections()[QQ_A]
    start = Mock()
    monkeypatch.setattr(NapCatSupervisor, "start", start)
    result = scan_manager.start_account(QQ_A, "http://127.0.0.1:8080/")
    start.assert_called_once_with("http://127.0.0.1:8080/", managed=True)
    instance = scan_manager._instances[QQ_A]
    assert instance._connection == saved
    assert instance.account_id == QQ_A and instance.scan_login
    assert result["connection_restart_required"]
    assert scan_manager.active_connections() == {}


def test_scan_relogin_keeps_active_address_and_token_until_backend_restart(
    scan_manager, monkeypatch,
):
    """已有正向账号编辑地址或密钥后，重新扫码不能提前应用未重启的配置。"""
    scan_manager.create_scan_account(QQ_A, "工作号", scan_manager.startup.read().revision)
    scan_manager.config = scan_manager._saved_config()
    active = scan_manager.active_connections()[QQ_A]
    scan_manager.update_account_profile(QQ_A, {
        "websocket_url": "ws://127.0.0.1:3009/", "websocket_token": TOKEN + "changed",
    }, scan_manager.startup.read().revision)
    monkeypatch.setattr(NapCatSupervisor, "start", Mock())
    result = scan_manager.relogin_account(QQ_A, "http://127.0.0.1:8080/")
    assert scan_manager._instances[QQ_A]._connection == active
    assert scan_manager.active_connections()[QQ_A] == active
    assert scan_manager._configured_connections()[QQ_A] != active
    assert result["connection_restart_required"]
