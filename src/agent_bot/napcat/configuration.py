"""配置所属 NapCat Node 与实例资料目录，不修改日常 QQ 的程序文件。"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from agent_bot.napcat.contracts import NapCatLaunch
from agent_bot.napcat.payload import NapCatPayload, is_link
from agent_bot.onebot_config import OneBotAccountConnection

if TYPE_CHECKING:
    from agent_bot.config import RuntimeConfig


class ConfigurationError(ValueError):
    """配置无法解析或持久化，公开错误不包含密钥和文件原文。"""


def atomic_write(path: Path, content: bytes) -> None:
    """同目录替换避免上游读到半份文件，失败时释放暂存资源。"""
    descriptor, name = tempfile.mkstemp(prefix=".agentbot-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def reverse_ws_url(backend_url: str) -> str:
    """只接受本后端就绪地址，兼容通配监听和 IPv6。"""
    parsed = urlsplit(backend_url)
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(parsed.hostname, parsed.hostname)
    if parsed.scheme != "http" or not host or parsed.port is None or parsed.username:
        raise ConfigurationError("后端连接地址无效。")
    address = f"[{host}]" if ":" in host else host
    return f"ws://{address}:{parsed.port}/onebot/v11/ws"


def read_object(path: Path) -> dict:
    """缺失文件表示首次创建，已有损坏配置则明确失败。"""
    value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(value, dict):
        raise ConfigurationError("NapCat 配置必须是对象。")
    return value


def configure_instance(
    directory: Path,
    payload: NapCatPayload,
    config: RuntimeConfig,
    backend_url: str,
    *,
    instance_directory: Path | None = None,
    webui_port: int | None = None,
    account_id: str | None = None,
    websocket_token: str | None = None,
    connection: OneBotAccountConnection | None = None,
    force_scan: bool = False,
) -> NapCatLaunch:
    """扫码账号开放本机正向 WS，旧反向账号保留原协议；地址和凭据逐账号隔离。"""
    if account_id is None and (config.onebot_v11_ws_urls or config.onebot_v11_api_roots):
        raise ConfigurationError("托管模式不能同时配置正向 OneBot 连接。")
    forward = None
    if connection is not None:
        if connection.mode == "forward_ws":
            forward = urlsplit(connection.websocket_url)
            if (forward.scheme != "ws" or forward.hostname != "127.0.0.1"
                    or forward.port is None or forward.path not in {"", "/"}):
                raise ConfigurationError("扫码登录仅允许程序自动配置的本机正向 WebSocket。")
        elif connection.mode != "reverse_ws":
            raise ConfigurationError("本机扫码登录需要 WebSocket 接入。")
        websocket_token = connection.access_token.get_secret_value()
    if account_id is not None and not websocket_token:
        raise ConfigurationError("请为此 QQ 设置独立 WebSocket 密钥并手动重启后端。")
    token = websocket_token if account_id is not None else (
        config.onebot_v11_access_token.get_secret_value()
    )
    url = connection.websocket_url if connection else reverse_ws_url(backend_url)
    instance_root = (instance_directory or directory / "data/napcat").resolve()
    base_root = directory.resolve()
    try:
        instance_root.relative_to(base_root)
    except ValueError as exc:
        raise ConfigurationError("NapCat 实例目录必须位于服务数据目录内。") from exc
    folder = instance_root / "config"
    profile = instance_root / "profile"
    changed: list[Path] = []
    originals: dict[Path, bytes | None] = {}
    try:
        for parent in (directory / "data", directory / "data/napcat",
                       instance_root.parent, instance_root, folder):
            if is_link(parent):
                raise ConfigurationError("托管配置目录不能是链接。")
        folder.mkdir(parents=True, exist_ok=True)
        # 在写入配置前检查资料目录，权限或链接错误同样走统一失败出口。
        for parent in (folder.parent / "qq", profile, profile / "AppData",
                       profile / "AppData/Roaming", profile / "AppData/Local"):
            if is_link(parent):
                raise ConfigurationError("托管资料目录不能是链接。")
            parent.mkdir(exist_ok=True)
        updates = {}
        for path in [folder / "onebot11.json", *sorted(folder.glob("onebot11_*.json"))]:
            data = read_object(path)
            network = data.setdefault("network", {})
            for kind in ("httpServers", "httpClients", "websocketServers", "websocketClients"):
                entries = network.setdefault(kind, [])
                if (not isinstance(entries, list)
                        or any(not isinstance(item, dict) for item in entries)):
                    raise ConfigurationError("NapCat 连接配置无效。")
                if any(item.get("enable") and item.get("name") != "agentbot-managed"
                       for item in entries):
                    raise ConfigurationError("托管目录含有其他已启用连接，请先停用。")
                # 显式准备扫码接入后只替换本程序的连接，避免旧反向客户端继续连接。
                network[kind] = [item for item in entries
                                 if item.get("name") != "agentbot-managed"]
            endpoint = {"name": "agentbot-managed", "enable": True,
                        "messagePostFormat": "array", "token": token,
                        "reportSelfMessage": False, "debug": False, "heartInterval": 30000}
            if forward is not None:
                endpoint.update(host="127.0.0.1", port=forward.port, enableForcePushEvent=True)
                network["websocketServers"].append(endpoint)
            else:
                endpoint.update(url=url, reconnectInterval=5000)
                network["websocketClients"].append(endpoint)
            updates[path] = data
        webui = read_object(folder / "webui.json")
        # 卡片扫码账号每次启动都要求手机确认，不能沿用先前的快速登录选择。
        if force_scan:
            webui["autoLoginAccount"] = ""
        account = webui.get("autoLoginAccount")
        if account and (not isinstance(account, str) or not account.isdecimal()):
            raise ConfigurationError("NapCat 自动登录账号必须是 QQ 号码。")
        port = webui_port if webui_port is not None else config.agent_bot_napcat_webui_port
        if not 1 <= port <= 65535:
            raise ConfigurationError("NapCat 登录页端口无效。")
        webui.update(host="127.0.0.1", port=port,
                     disableWebUI=False, enableXForwardedFor=False)
        webui.setdefault("token", secrets.token_urlsafe(32))
        updates[folder / "webui.json"] = webui
        for path in [folder / "napcat.json", *sorted(folder.glob("napcat_*.json"))]:
            logging = read_object(path)
            logging.update(fileLog=False, consoleLog=False, fileLogLevel="error",
                           consoleLogLevel="error")
            updates[path] = logging
        for path, data in updates.items():
            if is_link(path):
                raise ConfigurationError("托管配置文件不能是链接。")
            originals[path] = path.read_bytes() if path.exists() else None
            atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
            changed.append(path)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        for path in reversed(changed):
            original = originals[path]
            if original is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, original)
        raise ConfigurationError("NapCat 配置无法保存，请检查格式、连接冲突和写入权限。") from exc
    node = payload.root / "node"
    # 仅把程序需要的系统环境交给第三方进程，不传数据库、模型或会话秘密。
    environment = {name: value for name, value in os.environ.items()
                   if name.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
                                       "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
                                       "PROGRAMFILES", "PROGRAMFILES(X86)", "COMSPEC"}}
    environment.update({"USERPROFILE": str(profile.resolve()),
                        "APPDATA": str((profile / "AppData/Roaming").resolve()),
                        "LOCALAPPDATA": str((profile / "AppData/Local").resolve()),
                        "NAPCAT_WORKDIR": str(folder.parent.resolve()),
                        "NAPCAT_DISABLE_MULTI_PROCESS": "1", "NAPCAT_DISABLE_PIPE": "1",
                        "NAPCAT_FORCE_NODE_PROCESS": "1"})
    command = (str(node / "node.exe"), str(node / "agentbot-entry.cjs"))
    # 托管扫码账号不能传入上游快速登录参数，掉线后必须由用户确认新二维码。
    if account and not force_scan:
        command += ("-q", account)
    return NapCatLaunch(command, instance_root, environment, port)
