"""离线验证 QQ 账号凭据隔离、启动文件事务与 OneBot 握手边界。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from nonebot.drivers import Request
from nonebot.exception import WebSocketClosed
from pydantic import SecretStr, ValidationError

from agent_bot.config import RuntimeConfig
from agent_bot.integrations.onebot.adapter import AccountTokenAdapter, AccountWebSocket
from agent_bot.napcat.configuration import ConfigurationError, configure_instance
from agent_bot.napcat.supervisor import NapCatAccountManager
from agent_bot.onebot_config import OneBotAccountConnection, account_ws_path
from agent_bot.startup_settings import (
    StartupSettingsConflictError,
    StartupSettingsStore,
    StartupSettingsValidationError,
)
from agent_bot.static_config import STATIC_SETTING_NAMES, StaticConfig

TOKEN_A = "isolated-qq-account-a-secret-at-least-32-characters"
TOKEN_B = "isolated-qq-account-b-secret-at-least-32-characters"
TOKEN_C = "isolated-qq-account-c-secret-at-least-32-characters"
GLOBAL_TOKEN = "isolated-old-single-qq-token-at-least-32-characters"
SESSION_SECRET = "isolated-chat-session-secret-at-least-32-characters"


@pytest.fixture
def manager(tmp_path):
    """只创建隔离启动文件，账号操作不会启动线程或连接真实 QQ。"""
    (tmp_path / ".env").write_text(
        f"ONEBOT_V11_ACCESS_TOKEN={GLOBAL_TOKEN}\nCHAT_SESSION_SECRET={SESSION_SECRET}\n",
        encoding="utf-8",
    )
    config = RuntimeConfig(onebot_v11_access_token=GLOBAL_TOKEN, chat_session_secret=SESSION_SECRET)
    result = NapCatAccountManager(tmp_path, config)
    result.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    return result


def test_account_tokens_persist_and_apply_only_after_restart(manager, tmp_path):
    """修改一个 QQ 不影响其他 QQ，文件重读后才进入实例和协议鉴权。"""
    first = manager.create_account("12345678", "工作号", TOKEN_A, manager.startup.read().revision)
    manager.create_account("23456789", "客服号", TOKEN_B, manager.startup.read().revision)
    assert first["websocket_token_is_set"]
    assert first["websocket_token_restart_required"]
    assert manager.token_for_account("12345678") is None
    with pytest.raises(ConfigurationError, match="重启"):
        manager.start_account("12345678", "http://127.0.0.1:8080")

    manager.update_account_token("12345678", TOKEN_C, manager.startup.read().revision)
    configured = StaticConfig.model_validate(manager.startup.read().values)
    assert {key: item.access_token for key, item in configured.onebot_v11_accounts.items()} == {
        "12345678": SecretStr(TOKEN_C), "23456789": SecretStr(TOKEN_B),
    }
    restarted = NapCatAccountManager(
        tmp_path, RuntimeConfig.model_validate(configured.model_dump()),
    )
    assert restarted.token_for_account("12345678").get_secret_value() == TOKEN_C
    assert restarted.token_for_account("23456789").get_secret_value() == TOKEN_B
    assert restarted._instance(restarted._record("12345678"))._websocket_token == SecretStr(TOKEN_C)
    assert all(not item["websocket_token_restart_required"] for item in restarted.accounts())
    assert TOKEN_A not in repr(manager.accounts())
    assert TOKEN_B not in manager.account_file.read_text(encoding="utf-8")


def test_account_token_updates_reject_stale_and_duplicate_values(manager, tmp_path):
    """拒绝陈旧版本、跨账号及会话密钥复用；空输入保留，失败不改写启动配置。"""
    old_revision = manager.startup.read().revision
    manager.create_account("12345678", "工作号", TOKEN_A, old_revision)
    original = (tmp_path / ".env").read_bytes()
    with pytest.raises(StartupSettingsConflictError):
        manager.create_account("23456789", "客服号", TOKEN_B, old_revision)
    with pytest.raises(ConfigurationError):
        manager.create_account("23456789", "客服号", TOKEN_A, manager.startup.read().revision)
    with pytest.raises(ConfigurationError):
        manager.create_account(
            "23456789", "客服号", SESSION_SECRET, manager.startup.read().revision,
        )
    assert (tmp_path / ".env").read_bytes() == original
    manager.update_account_token("12345678", None, manager.startup.read().revision)
    assert manager._configured_tokens()["12345678"] == SecretStr(TOKEN_A)
    assert len(manager.accounts()) == 1


def test_explicit_account_can_save_retired_global_token(manager, tmp_path):
    """旧全局值可显式保存为某个 QQ 的 WS 密钥，但不能再分配给另一个 QQ。"""
    manager.create_account(
        "12345678", "外部账号", GLOBAL_TOKEN, manager.startup.read().revision,
        {"mode": "forward_ws", "websocket_url": "wss://qq.example.invalid/onebot"},
    )
    assert manager._configured_tokens()["12345678"] == SecretStr(GLOBAL_TOKEN)
    assert manager.token_for_account("12345678") is None
    manager.update_account_token("12345678", TOKEN_A, manager.startup.read().revision)
    manager.update_account_profile(
        "12345678", {"websocket_token": GLOBAL_TOKEN}, manager.startup.read().revision,
    )
    assert manager._configured_tokens()["12345678"] == SecretStr(GLOBAL_TOKEN)
    original = (tmp_path / ".env").read_bytes()
    with pytest.raises(ConfigurationError):
        manager.create_account(
            "23456789", "重复密钥", GLOBAL_TOKEN, manager.startup.read().revision,
        )
    assert (tmp_path / ".env").read_bytes() == original
    assert len(manager.accounts()) == 1
    configured = StaticConfig.model_validate(manager.startup.read().values)
    restarted = NapCatAccountManager(
        tmp_path, RuntimeConfig.model_validate(configured.model_dump()),
    )
    assert restarted.token_for_account("12345678") == SecretStr(GLOBAL_TOKEN)


def test_metadata_failure_rolls_back_token_file(manager, tmp_path, monkeypatch):
    """启动文件写入成功而账号清单失败时，两份状态一起回滚。"""
    original = (tmp_path / ".env").read_bytes()
    monkeypatch.setattr(manager, "_save_accounts", Mock(side_effect=OSError("offline failure")))
    with pytest.raises(ConfigurationError):
        manager.create_account("12345678", "工作号", TOKEN_A, manager.startup.read().revision)
    assert (tmp_path / ".env").read_bytes() == original
    assert manager.accounts() == []


def test_environment_account_tokens_are_read_only(manager, tmp_path, monkeypatch):
    """启动环境优先的密钥不能被网页写文件覆盖，也不能绕过只读状态新增账号。"""
    monkeypatch.setenv("ONEBOT_V11_ACCOUNTS", json.dumps({
        "12345678": {"websocket_url": f"ws://127.0.0.1{account_ws_path('12345678')}",
                     "access_token": TOKEN_A},
    }))
    manager.startup = StartupSettingsStore(tmp_path, STATIC_SETTING_NAMES)
    assert manager.connection_settings()["websocket_token_read_only"]
    original = (tmp_path / ".env").read_bytes()
    with pytest.raises(StartupSettingsValidationError):
        manager.create_account("23456789", "新账号", TOKEN_B, manager.startup.read().revision)
    assert (tmp_path / ".env").read_bytes() == original
    assert manager.accounts() == []


def test_account_without_explicit_connection_cannot_inherit_global_token(manager, tmp_path):
    """历史账号资料不启用连接，新增账号仍写入独立随机凭据。"""
    manager.add_account("12345678", "旧账号")
    migrated = NapCatAccountManager(tmp_path, manager.config)
    migrated.startup = manager.startup
    assert migrated.token_for_account("12345678") is None
    migrated.create_account("23456789", "新账号", None, migrated.startup.read().revision)
    tokens = migrated._configured_tokens()
    assert set(tokens) == {"23456789"}
    assert tokens["23456789"] != SecretStr(GLOBAL_TOKEN)
    assert len(tokens["23456789"].get_secret_value()) >= 32
    assert migrated.token_for_account("23456789") is None


def test_napcat_instances_receive_their_own_tokens(manager, tmp_path):
    """不同 QQ 的本地 NapCat 配置分别写入本账号 Token，不使用全局值。"""
    from agent_bot.napcat.payload import load_payload
    from napcat_fakes import make_payload

    payload = load_payload(make_payload(tmp_path / "runtime/napcat"))
    for account_id, token in (("12345678", TOKEN_A), ("23456789", TOKEN_B)):
        instance = tmp_path / "data/napcat/accounts" / account_id
        configure_instance(tmp_path, payload, manager.config, "http://127.0.0.1:8080",
                           instance_directory=instance, account_id=account_id,
                           websocket_token=token)
        client = json.loads((instance / "config/onebot11.json").read_text())[
            "network"]["websocketClients"][0]
        assert client["token"] == token
        assert token not in client["url"]


@pytest.mark.parametrize("tokens", [
    {"1234": TOKEN_A}, {"12345678": "short"},
    {"12345678": TOKEN_A, "23456789": TOKEN_A}, {"12345678": SESSION_SECRET},
    {"12345678": "*" * 40}, {"12345678": TOKEN_A + "\n"},
])
def test_invalid_or_reused_account_tokens_fail_without_disclosure(tokens):
    """账号格式、秘密长度与用途隔离由完整配置模型统一验证。"""
    with pytest.raises(ValidationError):
        RuntimeConfig(onebot_v11_access_token=GLOBAL_TOKEN, chat_session_secret=SESSION_SECRET,
                      onebot_v11_account_tokens=tokens)


@pytest.fixture
def adapter():
    """只替代驱动和全局事件钩子，握手认证仍执行真实适配器逻辑。"""
    result = AccountTokenAdapter(Mock(), accounts={
        account_id: OneBotAccountConnection(
            websocket_url=f"ws://127.0.0.1{account_ws_path(account_id)}", access_token=token,
        )
        for account_id, token in (("12345678", TOKEN_A), ("23456789", TOKEN_B))
    })
    result.bot_connect = Mock()
    result.bot_disconnect = Mock()
    return result


def request(account_id, token):
    """构造无秘密查询参数的 OneBot 认证头。"""
    return Request("GET", f"ws://127.0.0.1{account_ws_path(account_id)}", headers={
        "X-Self-ID": account_id, "Authorization": f"Bearer {token}",
    })


@pytest.mark.asyncio
@pytest.mark.parametrize(("account_id", "token", "accepted"), [
    ("12345678", TOKEN_A, True), ("23456789", TOKEN_B, True),
    ("23456789", TOKEN_A, False), ("12345678", TOKEN_B, False),
    ("34567890", TOKEN_A, False), ("12345678", GLOBAL_TOKEN, False),
])
async def test_websocket_authentication_binds_token_to_qq(adapter, account_id, token, accepted):
    """两个 QQ 分别接入；互换、全局和未知账号凭据在 accept 前被拒绝。"""
    socket = SimpleNamespace(
        request=request(account_id, token), accept=AsyncMock(), close=AsyncMock(),
        receive=AsyncMock(side_effect=WebSocketClosed(1000)),
    )
    await adapter._handle_ws(socket)
    assert socket.accept.called is accepted
    assert adapter.bot_connect.called is accepted
    assert token not in repr(socket.close.call_args_list)


@pytest.mark.asyncio
async def test_websocket_event_identity_matches_authenticated_qq():
    """存量连接收到身份不匹配的事件时关闭，避免事件归入错误的 QQ。"""
    socket = SimpleNamespace(request=request("12345678", TOKEN_A), close=AsyncMock(),
                             receive=AsyncMock(return_value=json.dumps({
                                 "post_type": "meta_event", "self_id": 23456789,
                             })))
    with pytest.raises(WebSocketClosed):
        await AccountWebSocket(socket).receive()
    socket.close.assert_awaited_once_with(1008, "QQ event identity does not match connection")
