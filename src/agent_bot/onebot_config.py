"""QQ 绑定的 OneBot 连接参数，统一约束协议、地址与凭据。"""

import re
import unicodedata
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from pydantic import (
    AnyUrl,
    BaseModel,
    ConfigDict,
    SecretStr,
    TypeAdapter,
    ValidationInfo,
    field_validator,
    model_validator,
)

if TYPE_CHECKING:
    from agent_bot.config import RuntimeConfig

OneBotMode = Literal["reverse_ws", "forward_ws", "http"]
_ADDRESS_ADAPTER = TypeAdapter(AnyUrl)


def account_ws_path(account_id: str) -> str:
    """固定账号接入路径，使 URL 与握手声明的 QQ 身份互相约束。"""
    return f"/onebot/v11/accounts/{account_id}/ws"


def account_http_path(account_id: str) -> str:
    """HTTP 上报也通过账号专用路径确定凭据归属。"""
    return f"/onebot/v11/accounts/{account_id}/http"


def default_account_ws_url(host: str, port: int, account_id: str) -> str:
    """为本机托管账号生成独立地址，通配监听使用本机回环地址。"""
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    address = f"[{host}]" if ":" in host else host
    return f"ws://{address}:{port}{account_ws_path(account_id)}"


class OneBotAccountConnection(BaseModel):
    """同一 QQ 的连接方式、地址和秘密一起保存，不引用其他账号的全局认证状态。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)

    mode: OneBotMode = "reverse_ws"
    websocket_url: str | None = None
    api_root: str | None = None
    access_token: SecretStr
    http_secret: SecretStr | None = None

    @field_validator("access_token", "http_secret")
    @classmethod
    def validate_secret(cls, value: SecretStr | None, info: ValidationInfo) -> SecretStr | None:
        """认证 Token 至少 32 字符；签名保留既有部署长度，所有秘密均拒绝控制字符。"""
        if value is not None:
            plain = value.get_secret_value()
            minimum = 32 if info.field_name == "access_token" else 1
            if (len(plain) < minimum or len(plain) > 4096 or set(plain) == {"*"}
                    or any(unicodedata.category(char) in {"Cc", "Cs"} for char in plain)):
                raise ValueError("OneBot secret is invalid or too short")
        return value

    @field_validator("websocket_url", "api_root")
    @classmethod
    def validate_address(cls, value: str | None) -> str | None:
        """地址不可携带密钥，按协议单独校验，避免凭据出现在 URL 或日志中。"""
        if value is None:
            return None
        if (not value or len(value) > 2048 or value != value.strip()
                or any(unicodedata.category(char) in {"Cc", "Cs"} for char in value)):
            raise ValueError("OneBot address is invalid")
        parsed = urlsplit(value)
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment):
            raise ValueError("OneBot address cannot contain credentials, query or fragment")
        _ADDRESS_ADAPTER.validate_python(value)
        if "\\" in value or any(char.isspace() for char in value):
            raise ValueError("OneBot address cannot contain whitespace or backslashes")
        # 访问 port 属性也校验非数字和越界端口。
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("OneBot port is invalid")
        return value

    @model_validator(mode="after")
    def validate_protocol(self) -> "OneBotAccountConnection":
        """只启用所选协议，禁止保存含糊的备用地址或跨协议自动回退。"""
        if self.mode in {"reverse_ws", "forward_ws"}:
            if (self.websocket_url is None
                    or urlsplit(self.websocket_url).scheme not in {"ws", "wss"}
                    or self.api_root is not None or self.http_secret is not None):
                raise ValueError("WebSocket mode requires only a ws/wss address and token")
        elif (self.api_root is None or urlsplit(self.api_root).scheme not in {"http", "https"}
              or self.websocket_url is not None):
            raise ValueError("HTTP mode requires only an http/https API address")
        if self.http_secret is not None and self.http_secret == self.access_token:
            raise ValueError("OneBot HTTP signature and access token must be different")
        return self


def validate_account_connections(
    accounts: dict[str, OneBotAccountConnection],
) -> dict[str, OneBotAccountConnection]:
    """QQ、凭据及连接目标一一对应；反向地址路径必须指向该 QQ。"""
    tokens: set[str] = set()
    targets: set[tuple[str, str]] = set()
    for account_id, connection in accounts.items():
        if not re.fullmatch(r"[1-9][0-9]{4,19}", account_id):
            raise ValueError("OneBot account ID is invalid")
        token = connection.access_token.get_secret_value()
        if token in tokens:
            raise ValueError("OneBot accounts must use distinct tokens")
        tokens.add(token)
        if (connection.mode == "reverse_ws"
                and urlsplit(connection.websocket_url).path != account_ws_path(account_id)):
            raise ValueError("Reverse WebSocket address must use this QQ account path")
        target = (connection.mode, connection.websocket_url or connection.api_root or "")
        if target in targets:
            raise ValueError("OneBot accounts must use distinct connection addresses")
        targets.add(target)
    return accounts


def connections_for_config(config: "RuntimeConfig") -> dict[str, OneBotAccountConnection]:
    """完整配置优先，旧 Token 映射补成账号专用反向地址，不复制无归属的全局地址。"""
    accounts = dict(config.onebot_v11_accounts)
    for account_id, token in config.onebot_v11_account_tokens.items():
        if account_id not in accounts:
            accounts[account_id] = OneBotAccountConnection(
                websocket_url=default_account_ws_url(str(config.host), config.port, account_id),
                access_token=token,
            )
    return validate_account_connections(accounts)
