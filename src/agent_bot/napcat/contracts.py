"""区分公开观察与含本机路径的内部启动参数，避免秘密进入管理响应。"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from agent_bot.onebot_config import OneBotConnector

NapCatMode = Literal["external", "managed"]
NapCatState = Literal["not_started", "starting", "running", "stopped", "failed", "plugin_disabled"]
NapCatErrorCode = Literal[
    "PAYLOAD_INVALID", "CONFIG_INVALID", "CONFIG_CONFLICT", "INSTANCE_BUSY", "PORT_UNAVAILABLE",
    "START_FAILED", "PROCESS_EXITED", "WEBUI_UNAVAILABLE", "PLATFORM_UNSUPPORTED",
    "AUTO_LOGIN_FAILED",
]


@dataclass(frozen=True)
class NapCatStatus:
    """仅公开有限状态和固定错误码，错误原文留在调用边界之外。"""

    mode: NapCatMode = "external"
    state: NapCatState = "not_started"
    webui_ready: bool = False
    error_code: NapCatErrorCode | None = None


@dataclass(frozen=True)
class NapCatPluginStatus:
    """插件卡片接收能力、状态和活动管理端口，不接触命令或密钥。"""

    available: bool
    plugin_enabled: bool
    status: NapCatStatus
    webui_port: int | None = None
    # 旧版单实例托管没有账号清单；使用 null 保留旧管理页面协议，避免把它误判为空的多账号列表。
    accounts: tuple["NapCatAccountStatus", ...] | None = None
    startup_revision: str | None = None
    websocket_token_read_only: bool = True
    connection_read_only: bool = True


@dataclass(frozen=True)
class NapCatAccountStatus:
    """多 QQ 卡片所需的公开状态，不包含实例目录、命令或密钥。"""

    account_id: str
    name: str
    port: int
    status: NapCatStatus
    connector: OneBotConnector = "napcat"
    websocket_token_is_set: bool = False
    websocket_token_restart_required: bool = False
    connection_mode: Literal["reverse_ws", "forward_ws", "http"] = "reverse_ws"
    websocket_url: str | None = None
    api_root: str | None = None
    http_secret_is_set: bool = False
    connection_restart_required: bool = False
    scan_login: bool = False


@dataclass(frozen=True)
class NapCatLogin:
    """仅返回扫码所需信息，不暴露 WebUI 密钥或短期管理凭据。"""

    status: Literal["generating", "waiting", "scanned", "connecting", "online", "error"]
    qr_code_url: str | None = field(default=None, repr=False)
    message: str | None = None


@dataclass(frozen=True)
class NapCatLaunch:
    """已校验的本地命令不参与 HTTP 响应或日志。"""

    command: tuple[str, ...] = field(repr=False)
    cwd: Path = field(repr=False)
    environment: dict[str, str] = field(repr=False)
    webui_port: int = 6099
