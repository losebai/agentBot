"""离线验证 QQ 的地址、协议、凭据及连接身份一起隔离。"""

import asyncio
import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from nonebot.adapters.onebot.v11 import Bot
from nonebot.drivers import ASGIMixin, Driver, HTTPClientMixin, Request, Response
from pydantic import SecretStr, ValidationError
from tests.unit.test_onebot_account_tokens import GLOBAL_TOKEN, SESSION_SECRET, TOKEN_A, TOKEN_B

from agent_bot.bootstrap import load_static_config, validate_onebot_driver
from agent_bot.config import RuntimeConfig
from agent_bot.integrations.onebot.adapter import AccountTokenAdapter
from agent_bot.napcat.configuration import ConfigurationError, configure_instance
from agent_bot.napcat.supervisor import NapCatAccountManager
from agent_bot.onebot_config import OneBotAccountConnection, connections_for_config
from agent_bot.startup_settings import (
    StartupSettingsConflictError,
    StartupSettingsStore,
    StartupSettingsValidationError,
)
from agent_bot.static_config import STATIC_SETTING_NAMES

QQ_A, QQ_B = "12345678", "23456789"
URL_A = f"ws://127.0.0.1:8080/onebot/v11/accounts/{QQ_A}/ws"
URL_B = f"wss://qq.example.invalid/onebot/v11/accounts/{QQ_B}/ws"


@pytest.fixture
def manager(tmp_path):
    """只使用独立启动文件和元数据，不启动任何 QQ 进程。"""
    (tmp_path / ".env").write_text(
        f"ONEBOT_V11_ACCESS_TOKEN={GLOBAL_TOKEN}\nCHAT_SESSION_SECRET={SESSION_SECRET}\n",
        encoding="utf-8",
    )
    config = RuntimeConfig(onebot_v11_access_token=GLOBAL_TOKEN, chat_session_secret=SESSION_SECRET)
    result = NapCatAccountManager(tmp_path, config)
    result.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    return result


def test_addresses_and_tokens_persist_per_qq_without_hot_switch(manager, tmp_path):
    """修改地址不覆盖本 QQ 的空密钥或另一 QQ；重启后才进入活动连接。"""
    manager.create_account(QQ_A, "工作号", TOKEN_A, manager.startup.read().revision,
                           {"websocket_url": URL_A})
    manager.create_account(QQ_B, "客服号", TOKEN_B, manager.startup.read().revision,
                           {"websocket_url": URL_B})
    before = manager.startup.read().revision
    updated_url = URL_A.replace("127.0.0.1:8080", "localhost:8080")
    manager.update_account_connection(QQ_A, {"websocket_url": updated_url}, before)
    with pytest.raises(StartupSettingsConflictError):
        manager.update_account_connection(QQ_B, {"websocket_url": URL_B}, before)
    saved = manager._configured_connections()
    assert saved[QQ_A].websocket_url == updated_url
    assert saved[QQ_A].access_token == SecretStr(TOKEN_A)
    assert saved[QQ_B].websocket_url == URL_B
    assert saved[QQ_B].access_token == SecretStr(TOKEN_B)
    assert manager.connection_for_account(QQ_A) is None
    assert all(item["connection_restart_required"] for item in manager.accounts())
    restored = RuntimeConfig.model_validate(load_static_config(
        env_file=str(tmp_path / ".env"),
    ).model_dump())
    restarted = NapCatAccountManager(tmp_path, restored)
    assert restarted.connection_for_account(QQ_A) == saved[QQ_A]
    assert restarted.connection_for_account(QQ_B) == saved[QQ_B]
    assert all(not item["connection_restart_required"] for item in restarted.accounts())
    assert TOKEN_A not in repr(manager.accounts())
    assert "onebot_v11_accounts" in STATIC_SETTING_NAMES


def test_protocol_changes_clear_old_target_and_keep_unedited_secrets(manager):
    """协议切换不保留隐含备用目标，签名密钥只通过明确 null 清除。"""
    manager.create_account(QQ_A, "工作号", TOKEN_A, manager.startup.read().revision)
    secret = "offline-http-signature-secret-at-least-32-characters"
    manager.update_account_connection(QQ_A, {
        "mode": "http", "api_root": "https://api.example.invalid/qq-a", "http_secret": secret,
    }, manager.startup.read().revision)
    manager.update_account_connection(QQ_A, {
        "api_root": "https://api.example.invalid/changed",
    }, manager.startup.read().revision)
    connection = manager._configured_connections()[QQ_A]
    assert connection.websocket_url is None
    assert connection.access_token == SecretStr(TOKEN_A)
    assert connection.http_secret == SecretStr(secret)
    manager.update_account_connection(QQ_A, {"http_secret": None}, manager.startup.read().revision)
    assert manager._configured_connections()[QQ_A].http_secret is None


def test_static_external_accounts_are_visible_without_managed_metadata(manager, tmp_path):
    """外部 OneBot 账号未创建 NapCat 目录时仍展示卡片并可读取本 QQ 地址。"""
    connection = OneBotAccountConnection(mode="forward_ws", websocket_url="ws://localhost:3101",
                                         access_token=TOKEN_A)
    config = manager.config.model_copy(update={"onebot_v11_accounts": {QQ_A: connection}})
    external = NapCatAccountManager(tmp_path, config)
    assert external.has_registered_accounts
    assert external.accounts()[0]["websocket_url"] == connection.websocket_url
    assert external.accounts()[0]["connection_mode"] == "forward_ws"
    assert external.accounts()[0]["connection_restart_required"] is False
    assert not external.account_file.exists()


def test_snowluma_connector_persists_and_cannot_start_napcat(manager, tmp_path):
    """SnowLuma 使用外部正向 WS 保存，不能误走 NapCat 托管启动。"""
    manager.create_account(
        QQ_A, "SnowLuma 账号", TOKEN_A, manager.startup.read().revision,
        {"mode": "forward_ws", "websocket_url": "ws://snowluma.invalid:3001/"},
        connector="snowluma",
    )
    assert manager.accounts()[0]["connector"] == "snowluma"
    assert manager._configured_connections()[QQ_A].connector == "snowluma"
    with pytest.raises(ConfigurationError, match="不能启动 NapCat"):
        manager.start_account(QQ_A, "http://127.0.0.1:8080/")

    restarted = NapCatAccountManager(tmp_path, RuntimeConfig.model_validate(load_static_config(
        env_file=str(tmp_path / ".env"),
    ).model_dump()))
    assert restarted.accounts()[0]["connector"] == "snowluma"


def test_switching_connector_through_connection_endpoint_requires_new_token(manager):
    """低层连接配置接口切换连接器时也必须更换本账号密钥。"""
    manager.create_account(
        QQ_A, "工作号", TOKEN_A, manager.startup.read().revision,
        {"mode": "forward_ws", "websocket_url": URL_A},
    )
    with pytest.raises(ConfigurationError, match="重新填写独立 WebSocket 密钥"):
        manager.update_account_connection(
            QQ_A, {"connector": "snowluma"}, manager.startup.read().revision,
        )
    assert manager._configured_connections()[QQ_A].connector == "napcat"


def test_environment_account_connections_cannot_be_overridden(manager, tmp_path, monkeypatch):
    """账号地址与秘密被环境覆盖时整条连接只读，网页不得虚假保存文件。"""
    monkeypatch.setenv("ONEBOT_V11_ACCOUNTS", json.dumps({QQ_A: {
        "mode": "reverse_ws", "websocket_url": URL_A, "access_token": TOKEN_A,
    }}))
    manager.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    assert manager.connection_settings()["connection_read_only"]
    original = (tmp_path / ".env").read_bytes()
    with pytest.raises(StartupSettingsValidationError):
        manager.create_account(QQ_B, "新 QQ", TOKEN_B, manager.startup.read().revision)
    assert (tmp_path / ".env").read_bytes() == original


@pytest.mark.parametrize("changes", [
    {"websocket_url": f"ws://127.0.0.1:8080/onebot/v11/accounts/{QQ_B}/ws"},
    {"websocket_url": URL_A + "?token=private"},
    {"websocket_url": URL_A.replace("ws://", "http://")},
    {"mode": "forward_ws", "websocket_url": "ws://user:password@localhost:3000/ws"},
    {"mode": "http", "api_root": "file:///private"},
    {"mode": "http", "api_root": "https://api.invalid", "http_secret": SESSION_SECRET},
])
def test_invalid_account_addresses_leave_startup_file_unchanged(manager, tmp_path, changes):
    """错误协议、错误 QQ 路径和带凭据的地址不得写入磁盘。"""
    manager.create_account(QQ_A, "工作号", TOKEN_A, manager.startup.read().revision)
    original = (tmp_path / ".env").read_bytes()
    with pytest.raises(ConfigurationError):
        manager.update_account_connection(QQ_A, changes, manager.startup.read().revision)
    assert (tmp_path / ".env").read_bytes() == original


def test_managed_napcat_uses_own_address_with_other_accounts_forward_connections(
    manager, tmp_path,
):
    """托管配置分别写入 QQ 地址和 Token；其他账号的正向地址不造成全局冲突。"""
    from agent_bot.napcat.payload import load_payload
    from napcat_fakes import make_payload

    config = manager.config.model_copy(update={"onebot_v11_ws_urls": {"ws://unused.invalid"}})
    payload = load_payload(make_payload(tmp_path / "runtime/napcat"))
    for account_id, url, token in ((QQ_A, URL_A, TOKEN_A), (QQ_B, URL_B, TOKEN_B)):
        connection = OneBotAccountConnection(websocket_url=url, access_token=token)
        instance = tmp_path / "data/napcat/accounts" / account_id
        configure_instance(tmp_path, payload, config, "http://127.0.0.1:8080",
                           instance_directory=instance, account_id=account_id,
                           connection=connection)
        client = json.loads((instance / "config/onebot11.json").read_text())["network"][
            "websocketClients"][0]
        assert (client["url"], client["token"]) == (url, token)


class OfflineHTTPDriver(Driver, ASGIMixin, HTTPClientMixin):
    """仅供 Mock 声明协议能力，测试不会构造驱动或打开监听。"""


def test_adapter_without_accounts_registers_no_ingress():
    """全新部署还没有账号时，不开放任何 OneBot 入站路由。"""
    driver = Mock(spec=OfflineHTTPDriver)
    AccountTokenAdapter(driver, accounts={})
    driver.setup_websocket_server.assert_not_called()
    driver.setup_http_server.assert_not_called()


def test_adapter_registers_separate_reverse_routes():
    """真实路由注册过程生成每 QQ 独立路径，不再注册公共绕过入口。"""
    driver = Mock(spec=OfflineHTTPDriver)
    accounts = {QQ_A: OneBotAccountConnection(websocket_url=URL_A, access_token=TOKEN_A),
                QQ_B: OneBotAccountConnection(websocket_url=URL_B, access_token=TOKEN_B)}
    AccountTokenAdapter(driver, accounts=accounts)
    assert [str(call.args[0].path) for call in driver.setup_websocket_server.call_args_list] == [
        f"/onebot/v11/accounts/{QQ_A}/ws", f"/onebot/v11/accounts/{QQ_B}/ws",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(("url", "account_id", "token", "accepted"), [
    (URL_A, QQ_A, TOKEN_A, True), (URL_B, QQ_B, TOKEN_B, True),
    (URL_A, QQ_B, TOKEN_B, False), (URL_B, QQ_A, TOKEN_A, False),
    (URL_A, QQ_A, TOKEN_B, False), ("ws://localhost/onebot/v11/ws", QQ_A, TOKEN_A, False),
])
async def test_reverse_route_identity_and_token_must_all_match(url, account_id, token, accepted):
    """即使知道另一账号合法凭据，也不能从该账号以外的地址接入。"""
    from nonebot.exception import WebSocketClosed

    accounts = {QQ_A: OneBotAccountConnection(websocket_url=URL_A, access_token=TOKEN_A),
                QQ_B: OneBotAccountConnection(websocket_url=URL_B, access_token=TOKEN_B)}
    adapter = AccountTokenAdapter(Mock(), accounts=accounts)
    socket = SimpleNamespace(request=Request("GET", url, headers={
        "X-Self-ID": account_id, "Authorization": f"Bearer {token}",
    }), accept=AsyncMock(), close=AsyncMock(),
        receive=AsyncMock(side_effect=WebSocketClosed(1000)))
    await adapter._handle_ws(socket)
    assert socket.accept.called is accepted
    assert not adapter.connections
    assert not adapter.bots


@pytest.mark.asyncio
async def test_forward_ws_uses_bound_url_token_and_rejects_wrong_qq(monkeypatch):
    """真实正向连接循环使用各 QQ 目标及认证头，错误 QQ 生命周期不能建立 Bot。"""
    accounts = {
        QQ_A: OneBotAccountConnection(mode="forward_ws", websocket_url="ws://localhost:3001/ws",
                                     access_token=TOKEN_A),
        QQ_B: OneBotAccountConnection(mode="forward_ws", websocket_url="ws://localhost:3002/ws",
                                     access_token=TOKEN_B),
    }
    adapter = AccountTokenAdapter(Mock(), accounts=accounts)
    requests = []
    sockets = []

    @asynccontextmanager
    async def websocket(request):
        """模拟客户端返回另一 QQ，观察连接是否在事件分发前拒绝。"""
        requests.append(request)
        other = QQ_B if request.headers["x-self-id"] == QQ_A else QQ_A
        socket = SimpleNamespace(receive=AsyncMock(return_value=json.dumps({
            "post_type": "meta_event", "meta_event_type": "lifecycle", "sub_type": "connect",
            "self_id": int(other), "time": 1,
        })), close=AsyncMock())
        sockets.append(socket)
        yield socket

    monkeypatch.setattr(adapter, "websocket", websocket)
    for account_id, connection in accounts.items():
        await adapter._forward_account_ws(account_id, connection)
    assert [str(item.url) for item in requests] == [
        item.websocket_url for item in accounts.values()
    ]
    assert [item.headers["authorization"] for item in requests] == [
        f"Bearer {TOKEN_A}", f"Bearer {TOKEN_B}",
    ]
    assert all(item.close.called for item in sockets)
    assert adapter.bots == {} and adapter.connections == {}


@pytest.mark.asyncio
async def test_forward_connection_validates_subsequent_events_and_cleans_up(monkeypatch):
    """正确生命周期后伪造另一个 QQ 的事件也会断开，已连接 Bot 与任务正常收尾。"""
    connection = OneBotAccountConnection(mode="forward_ws", websocket_url="ws://localhost:3001",
                                         access_token=TOKEN_A)
    adapter = AccountTokenAdapter(Mock(), accounts={QQ_A: connection})
    socket = SimpleNamespace(receive=AsyncMock(side_effect=[json.dumps({
        "post_type": "meta_event", "meta_event_type": "lifecycle", "sub_type": "connect",
        "self_id": int(QQ_A), "time": 1,
    }), json.dumps({"post_type": "message", "self_id": int(QQ_B)})]), close=AsyncMock())

    @asynccontextmanager
    async def websocket(request):
        """只提供内存事件，不发起网络连接。"""
        yield socket

    monkeypatch.setattr(adapter, "websocket", websocket)
    handle = AsyncMock()
    monkeypatch.setattr(Bot, "handle_event", handle)
    await adapter._forward_account_ws(QQ_A, connection)
    await asyncio.gather(*adapter.tasks)
    assert handle.await_count == 1
    assert not adapter.bots and not adapter.connections


@pytest.mark.asyncio
async def test_http_api_and_signature_use_each_accounts_own_credentials():
    """HTTP 请求真正发送到各 QQ 地址并带各自 Token，签名不能跨账号复用。"""
    secret_a, secret_b = TOKEN_A + "signature", TOKEN_B + "signature"
    accounts = {
        QQ_A: OneBotAccountConnection(mode="http", api_root="http://localhost:3101/api",
                                     access_token=TOKEN_A, http_secret=secret_a),
        QQ_B: OneBotAccountConnection(mode="http", api_root="http://localhost:3102/api",
                                     access_token=TOKEN_B, http_secret=secret_b),
    }
    driver = Mock(spec=OfflineHTTPDriver)
    driver.config = SimpleNamespace(api_timeout=10)
    driver.request = AsyncMock(return_value=Response(200, content=json.dumps({
        "status": "ok", "retcode": 0, "data": {"ok": True},
    })))
    adapter = AccountTokenAdapter(driver, accounts=accounts)
    for account_id in accounts:
        assert await adapter._call_api(Bot(adapter, account_id), "get_login_info") == {"ok": True}
    requests = [item.args[0] for item in driver.request.call_args_list]
    assert [str(item.url) for item in requests] == [
        "http://localhost:3101/api/get_login_info", "http://localhost:3102/api/get_login_info",
    ]
    assert [item.headers["authorization"] for item in requests] == [
        f"Bearer {TOKEN_A}", f"Bearer {TOKEN_B}",
    ]
    body = b"{}"
    signature = "sha1=" + hmac.new(secret_a.encode(), body, hashlib.sha1).hexdigest()
    request = Request("POST", f"http://localhost/onebot/v11/accounts/{QQ_A}/http", content=body,
                      headers={"X-Self-ID": QQ_A, "X-Signature": signature})
    assert (await adapter._handle_http(request)).status_code == 403
    assert adapter._check_signature(request) is None
    request.headers["x-self-id"] = QQ_B
    assert adapter._check_signature(request).status_code == 403
    assert adapter._check_account_route(request, "http").status_code == 403


def test_driver_capabilities_are_checked_for_account_connections(manager):
    """每 QQ 选择的协议缺少客户端驱动时清晰失败，不忽略此账号。"""
    config = manager.config.model_copy(update={"onebot_v11_accounts": {
        QQ_A: OneBotAccountConnection(mode="forward_ws", websocket_url="ws://localhost:3001",
                                     access_token=TOKEN_A),
    }})
    with pytest.raises(ValueError, match="websockets"):
        validate_onebot_driver(Mock(), config)
    config = config.model_copy(update={"onebot_v11_accounts": {
        QQ_A: OneBotAccountConnection(mode="http", api_root="http://localhost:3101",
                                     access_token=TOKEN_A),
    }})
    with pytest.raises(ValueError, match="httpx"):
        validate_onebot_driver(Mock(), config)
    validate_onebot_driver(Mock(spec=OfflineHTTPDriver), config)


def test_duplicate_targets_and_tokens_are_rejected(manager):
    """两个 QQ 不得误连同一个正向服务，完整账号结构执行统一密钥约束。"""
    accounts = {account_id: {"mode": "forward_ws", "websocket_url": "ws://localhost:3001",
                             "access_token": token}
                for account_id, token in ((QQ_A, TOKEN_A), (QQ_B, TOKEN_B))}
    with pytest.raises(ValidationError):
        RuntimeConfig.model_validate(
            manager.config.model_dump() | {"onebot_v11_accounts": accounts},
        )
    assert connections_for_config(manager.config) == {}
