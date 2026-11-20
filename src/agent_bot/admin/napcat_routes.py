"""Web 管理 QQ 正向 WS 配置，桌面额外控制所属 NapCat 扫码实例。"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Literal

import nonebot
from fastapi import APIRouter, Request
from nonebot.drivers import WebSocketClientMixin
from nonebot.exception import WebSocketClosed
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from starlette.responses import JSONResponse
from websockets.exceptions import WebSocketException

from agent_bot.napcat.configuration import ConfigurationError
from agent_bot.napcat.contracts import NapCatAccountStatus, NapCatPluginStatus, NapCatStatus
from agent_bot.napcat.webui import WebUIError
from agent_bot.onebot_config import OneBotAccountConnection, OneBotConnector, OneBotMode
from agent_bot.startup_settings import StartupSettingsConflictError, StartupSettingsError

if TYPE_CHECKING:
    from agent_bot.napcat.supervisor import NapCatAccountManager, NapCatSupervisor


class NapCatAccountCreate(BaseModel):
    """NapCat 扫码或 SnowLuma 外部正向 WS 必须明确选择连接器。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    account_id: str | None = Field(default=None, pattern=r"^[1-9][0-9]{4,19}$")
    name: str = Field(default="", max_length=100)
    connector: OneBotConnector = "napcat"
    websocket_token: SecretStr | None = Field(default=None, max_length=4096)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    mode: Literal["scan", "forward_ws"] = "scan"
    websocket_url: str | None = Field(default=None, max_length=2048)

    @model_validator(mode="after")
    def validate_connection(self) -> NapCatAccountCreate:
        """正向 WS 的 QQ 身份由已认证连接读取，页面不能指定或伪造账号。"""
        if self.connector == "snowluma" and self.mode != "forward_ws":
            raise ValueError("SnowLuma 连接器必须使用正向 WebSocket。")
        if self.mode == "forward_ws":
            if self.account_id is not None:
                raise ValueError("正向 WS 连接无需填写 QQ 号码，将自动获取登录账号。")
            if not self.websocket_url or not self.websocket_token:
                raise ValueError("正向 WS 连接必须填写地址和独立密钥。")
        elif self.account_id is None:
            raise ValueError("扫码登录需要指定 QQ 号码。")
        return self


async def read_forward_account_id(connection: OneBotAccountConnection) -> str:
    """通过一次已认证 WS 查询登录 QQ；超时、取消或失败均释放连接且不重试。"""
    driver = nonebot.get_driver()
    if not isinstance(driver, WebSocketClientMixin):
        raise ConfigurationError("当前后端驱动不支持正向 WebSocket 连接。")
    request = nonebot.drivers.Request("GET", connection.websocket_url, timeout=10, headers={
        "Authorization": "Bearer " + connection.access_token.get_secret_value(),
    })
    try:
        async with asyncio.timeout(10), driver.websocket(request) as socket:
            await socket.send_text(json.dumps({
                "action": "get_login_info", "params": {}, "echo": "agentbot.login_info",
            }))
            while True:
                result = json.loads(await socket.receive())
                if not isinstance(result, dict):
                    raise ConfigurationError("QQ 正向 WS 返回了无效的 OneBot 数据。")
                # 心跳和生命周期事件不属于本次查询，只接受对应 echo 的登录信息回执。
                if result.get("echo") != "agentbot.login_info":
                    continue
                if result.get("status") != "ok" or result.get("retcode") != 0:
                    raise ConfigurationError("无法获取 QQ 账号，请确认 QQ 客户端已登录。")
                data = result.get("data")
                account_id = str(data.get("user_id")) if isinstance(data, dict) else ""
                if not re.fullmatch(r"[1-9][0-9]{4,19}", account_id):
                    raise ConfigurationError("QQ 客户端未返回有效的登录账号。")
                return account_id
    except TimeoutError:
        raise ConfigurationError(
            "获取 QQ 账号超时，请检查正向 WS 服务和 QQ 登录状态。",
        ) from None
    except (OSError, WebSocketException, WebSocketClosed):
        raise ConfigurationError(
            "无法连接 QQ 正向 WS，请检查地址、密钥及登录状态。",
        ) from None
    except json.JSONDecodeError:
        raise ConfigurationError("QQ 正向 WS 返回了无效的 OneBot 数据。") from None


class NapCatAccountConnectionUpdate(BaseModel):
    """只接收目标 QQ 的已编辑字段，空密钥保留，签名密钥 null 表示显式清除。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    connector: OneBotConnector | None = None
    mode: OneBotMode | None = None
    websocket_url: str | None = Field(default=None, max_length=2048)
    api_root: str | None = Field(default=None, max_length=2048)
    websocket_token: SecretStr | None = Field(default=None, max_length=4096)
    http_secret: SecretStr | None = Field(default=None, max_length=4096)


class NapCatAccountTokenUpdate(BaseModel):
    """密钥不回填，空输入保持原值，文件版本避免覆盖其他窗口的保存。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    websocket_token: SecretStr = Field(max_length=4096)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class NapCatAccountScanSetup(BaseModel):
    """只接受启动文件版本，不允许扫码页面指定协议、端口、地址或命令。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class NapCatAccountProfileUpdate(BaseModel):
    """编辑 QQ 卡片的连接器、备注、正向 WS 地址和本账号密钥。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    connector: OneBotConnector | None = None
    websocket_url: str | None = Field(default=None, min_length=1, max_length=2048)
    websocket_token: SecretStr | None = Field(default=None, max_length=4096)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class NapCatAccountDelete(BaseModel):
    """删除 QQ 账号时使用启动文件版本避免误删其他窗口的新配置。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


def install_napcat_routes(
    router: APIRouter, provider: Callable[[], NapCatStatus], *, password_required: bool = False,
) -> None:
    """同源管理员可保存连接配置；扫码和进程控制仍限定本机桌面。"""

    def reject(code: str, message: str, status: int) -> JSONResponse:
        """错误使用固定文案，不回传 OS、配置或第三方异常正文。"""
        return JSONResponse({"code": code, "message": message}, status_code=status)

    def account_context(request: Request) -> NapCatSupervisor | NapCatAccountManager | JSONResponse:
        """远程配置要求管理员认证和同源来源；桌面能力继续仅供本机使用。"""
        local = (request.client is not None and request.client.host in {"127.0.0.1", "::1"}
                 and request.url.hostname in {"127.0.0.1", "localhost", "::1"})
        if (request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}"
                or (not local and (not password_required
                                   or getattr(request.app.state, "napcat_backend_url", None)))):
            return reject("NAPCAT_LOCAL_ONLY", "请在同源管理页面操作 QQ 插件。", 403)
        supervisor = getattr(request.app.state, "napcat", None)
        if supervisor is None:
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前入口不支持多 QQ 账号管理。", 409)
        if "qqbot" not in supervisor.config.app_enabled_plugins:
            return reject("NAPCAT_PLUGIN_DISABLED", "请先启用 QQ 插件并重启后端。", 409)
        return supervisor

    def context(request: Request) -> NapCatSupervisor | NapCatAccountManager | JSONResponse:
        """写操作要求回环来源和同源 Origin，免密码桌面也不能被跨站页面控制。"""
        if (request.client is None or request.client.host not in {"127.0.0.1", "::1"}
                or request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
                or request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}"):
            return reject("NAPCAT_LOCAL_ONLY", "请在本机管理页面操作 QQ 插件。", 403)
        supervisor = getattr(request.app.state, "napcat", None)
        if supervisor is None or not getattr(request.app.state, "napcat_backend_url", None):
            return reject("NAPCAT_DESKTOP_REQUIRED", "此入口需要 Windows 桌面版。", 409)
        if "qqbot" not in supervisor.config.app_enabled_plugins:
            return reject("NAPCAT_PLUGIN_DISABLED", "请先启用 QQ 插件并重启后端。", 409)
        return supervisor

    @router.get("/napcat/status", response_model=NapCatStatus)
    async def napcat_status() -> NapCatStatus:
        """读取进程内存，不因页面查询启动或探测外部程序。"""
        return provider()

    @router.get("/napcat/plugin")
    async def plugin_state(request: Request) -> NapCatPluginStatus:
        """能力信息只含布尔值及公开状态，不提供 WebUI 密钥或地址。"""
        supervisor = getattr(request.app.state, "napcat", None)
        status = provider()
        accounts = None
        # Web 和桌面管理器都返回账号列表，空列表也能直接新增首个账号。
        if supervisor is not None and hasattr(supervisor, "accounts"):
            accounts = tuple(
                NapCatAccountStatus(**item) for item in supervisor.accounts()
            )
        return NapCatPluginStatus(
            available=supervisor is not None and bool(
                getattr(request.app.state, "napcat_backend_url", None)),
            plugin_enabled=supervisor is not None and "qqbot" in (
                supervisor.config.app_enabled_plugins),
            status=status,
            webui_port=(supervisor.config.agent_bot_napcat_webui_port
                        if supervisor is not None and status.webui_ready else None),
            accounts=accounts,
            **(supervisor.connection_settings() if supervisor is not None
               and hasattr(supervisor, "connection_settings") else {}),
        )

    @router.get("/napcat/accounts")
    async def accounts(request: Request) -> list[NapCatAccountStatus]:
        """读取已登记账号的状态，不因查询启动第三方进程。"""
        supervisor = getattr(request.app.state, "napcat", None)
        if supervisor is None or not hasattr(supervisor, "accounts"):
            return []
        return [NapCatAccountStatus(**item) for item in supervisor.accounts()]

    @router.post("/napcat/accounts", status_code=201)
    async def add_account(request: Request, body: NapCatAccountCreate):
        """Web 先查询真实 QQ 再保存正向 WS，获取身份失败不会创建账号或改写文件。"""
        supervisor = account_context(request) if body.mode == "forward_ws" else context(request)
        if isinstance(supervisor, JSONResponse) or not hasattr(supervisor, "create_account"):
            return supervisor if isinstance(supervisor, JSONResponse) else reject(
                "NAPCAT_MULTI_UNAVAILABLE", "当前 QQ 接入不支持本地多账号管理。", 409,
            )
        try:
            if body.mode == "forward_ws":
                settings = await asyncio.to_thread(supervisor.connection_settings)
                if settings["connection_read_only"]:
                    raise StartupSettingsError("账号配置只读，不能通过文件修改。")
                if settings["startup_revision"] != body.startup_revision:
                    raise StartupSettingsConflictError("启动配置已被修改，请重新加载。")
                connection = OneBotAccountConnection(
                    mode="forward_ws", websocket_url=body.websocket_url,
                    access_token=body.websocket_token,
                )
                account_id = await read_forward_account_id(connection)
                return NapCatAccountStatus(**await asyncio.to_thread(
                    supervisor.create_account, account_id, body.name or account_id,
                    body.websocket_token.get_secret_value(), body.startup_revision,
                    {"mode": "forward_ws", "websocket_url": body.websocket_url},
                    connector=body.connector,
                ))
            return NapCatAccountStatus(**await asyncio.to_thread(
                supervisor.create_scan_account, body.account_id, body.name or body.account_id,
                body.startup_revision,
                token=body.websocket_token.get_secret_value() if body.websocket_token else None,
                websocket_url=body.websocket_url,
            ))
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)
        except StartupSettingsConflictError as exc:
            return reject("STARTUP_REVISION_CONFLICT", str(exc), 409)
        except StartupSettingsError as exc:
            return reject("NAPCAT_TOKEN_SAVE_FAILED", str(exc), 422)

    @router.post("/napcat/accounts/{account_id}/scan")
    async def prepare_account_scan(
        request: Request, account_id: str, body: NapCatAccountScanSetup,
    ):
        """用户显式为旧账号准备扫码接入，自动生成正向 WS 后仍须手动重启生效。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "prepare_scan_account"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前入口不支持扫码账号管理。", 409)
        try:
            return NapCatAccountStatus(**await asyncio.to_thread(
                supervisor.prepare_scan_account, account_id, body.startup_revision,
            ))
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)
        except StartupSettingsConflictError as exc:
            return reject("STARTUP_REVISION_CONFLICT", str(exc), 409)
        except StartupSettingsError as exc:
            return reject("NAPCAT_CONNECTION_SAVE_FAILED", str(exc), 422)

    @router.patch("/napcat/accounts/{account_id}/connection")
    async def update_account_connection(
        request: Request, account_id: str, body: NapCatAccountConnectionUpdate,
    ):
        """地址、协议与秘密按同一 QQ 保存，不重启或切换任何运行连接。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "update_account_connection"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前入口不支持多 QQ 连接管理。", 409)
        changes = body.model_dump(exclude={"startup_revision"}, exclude_unset=True)
        for key in ("websocket_token", "http_secret"):
            if isinstance(changes.get(key), SecretStr):
                plain = changes[key].get_secret_value()
                if not plain:
                    changes.pop(key)
                elif key == "websocket_token":
                    changes[key] = plain
        if not changes:
            return reject("NAPCAT_ACCOUNT_INVALID", "请先修改此 QQ 的连接配置。", 422)
        try:
            result = await asyncio.to_thread(
                supervisor.update_account_connection, account_id, changes, body.startup_revision,
            )
            return NapCatAccountStatus(**result)
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)
        except StartupSettingsConflictError as exc:
            return reject("STARTUP_REVISION_CONFLICT", str(exc), 409)
        except StartupSettingsError as exc:
            return reject("NAPCAT_CONNECTION_SAVE_FAILED", str(exc), 422)

    @router.patch("/napcat/accounts/{account_id}")
    async def update_account_profile(
        request: Request, account_id: str, body: NapCatAccountProfileUpdate,
    ):
        """保存卡片备注和该 QQ 的正向 NapCat WS 配置，不切换运行连接。"""
        supervisor = account_context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "update_account_profile"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前入口不支持多 QQ 连接管理。", 409)
        changes = body.model_dump(exclude={"startup_revision"}, exclude_unset=True)
        if any(value is None for key, value in changes.items() if key != "websocket_token"):
            return reject("NAPCAT_ACCOUNT_INVALID", "QQ 备注和连接地址不能为空。", 422)
        token = changes.get("websocket_token")
        if isinstance(token, SecretStr):
            changes["websocket_token"] = token.get_secret_value() or None
        if not changes:
            return reject("NAPCAT_ACCOUNT_INVALID", "请先修改此 QQ 的配置。", 422)
        try:
            result = await asyncio.to_thread(
                supervisor.update_account_profile, account_id, changes, body.startup_revision,
            )
            return NapCatAccountStatus(**result)
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)
        except StartupSettingsConflictError as exc:
            return reject("STARTUP_REVISION_CONFLICT", str(exc), 409)
        except StartupSettingsError as exc:
            return reject("NAPCAT_CONNECTION_SAVE_FAILED", str(exc), 422)

    @router.delete("/napcat/accounts/{account_id}")
    async def delete_account(
        request: Request, account_id: str, body: NapCatAccountDelete,
    ):
        """删除账号清单和启动连接，停止所属实例并保留本地聊天及资料。"""
        supervisor = account_context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "delete_account"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前入口不支持多 QQ 连接管理。", 409)
        try:
            await asyncio.to_thread(
                supervisor.delete_account, account_id, body.startup_revision,
            )
            return {"deleted": True, "account_id": account_id}
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)
        except StartupSettingsConflictError as exc:
            return reject("STARTUP_REVISION_CONFLICT", str(exc), 409)
        except StartupSettingsError as exc:
            return reject("NAPCAT_CONNECTION_SAVE_FAILED", str(exc), 422)

    @router.patch("/napcat/accounts/{account_id}/token")
    async def update_account_token(
        request: Request, account_id: str, body: NapCatAccountTokenUpdate,
    ):
        """只保存指定账号的 OneBot Token，不改变运行连接或启动进程。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "update_account_token"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前 QQ 接入不支持本地多账号管理。", 409)
        try:
            result = await asyncio.to_thread(
                supervisor.update_account_token, account_id,
                body.websocket_token.get_secret_value() or None, body.startup_revision,
            )
            return NapCatAccountStatus(**result)
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)
        except StartupSettingsConflictError as exc:
            return reject("STARTUP_REVISION_CONFLICT", str(exc), 409)
        except StartupSettingsError as exc:
            return reject("NAPCAT_TOKEN_SAVE_FAILED", str(exc), 422)

    @router.post("/napcat/accounts/{account_id}/start")
    async def start_account(request: Request, account_id: str):
        """启动指定 QQ 的独立 NapCat 实例，不接收命令或目录参数。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "start_account"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前 QQ 接入不支持本地多账号管理。", 409)
        try:
            result = await asyncio.to_thread(
                supervisor.start_account, account_id, request.app.state.napcat_backend_url,
            )
            return NapCatAccountStatus(**result)
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)

    @router.post("/napcat/accounts/{account_id}/relogin")
    async def relogin_account(request: Request, account_id: str):
        """用户主动重新扫码时重建所属实例，不重启管理后端。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "relogin_account"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前入口不支持重新扫码登录。", 409)
        try:
            result = await asyncio.to_thread(
                supervisor.relogin_account, account_id, request.app.state.napcat_backend_url,
            )
            return NapCatAccountStatus(**result)
        except (ConfigurationError, RuntimeError):
            return reject("NAPCAT_RELOGIN_FAILED", "QQ 重新扫码未完成，请检查账号状态后重试。", 409)

    async def account_login_result(
        request: Request, account_id: str, *, refresh: bool,
    ) -> JSONResponse:
        """读取指定 QQ 的短期扫码信息，页面离开后不继续缓存二维码。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        if not hasattr(supervisor, "login_account"):
            return reject("NAPCAT_MULTI_UNAVAILABLE", "当前 QQ 接入不支持本地多账号管理。", 409)
        try:
            result = await asyncio.to_thread(
                supervisor.login_account, account_id, refresh=refresh,
            )
        except (ConfigurationError, WebUIError) as exc:
            response = reject("NAPCAT_LOGIN_UNAVAILABLE", str(exc), 409)
            response.headers["Cache-Control"] = "no-store"
            return response
        return JSONResponse(asdict(result), headers={"Cache-Control": "no-store"})

    @router.post("/napcat/accounts/{account_id}/login")
    async def account_login(request: Request, account_id: str) -> JSONResponse:
        """读取指定账号现有二维码，不主动换码。"""
        return await account_login_result(request, account_id, refresh=False)

    @router.post("/napcat/accounts/{account_id}/login/refresh")
    async def account_login_refresh(request: Request, account_id: str) -> JSONResponse:
        """只在用户点击刷新时让指定账号生成新二维码。"""
        return await account_login_result(request, account_id, refresh=True)

    @router.post("/napcat/start", response_model=NapCatStatus)
    async def start(request: Request) -> NapCatStatus | JSONResponse:
        """仅使用后端实际监听地址，启动工作线程而不阻塞管理请求。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        try:
            await asyncio.to_thread(
                supervisor.start, request.app.state.napcat_backend_url, managed=True,
            )
        except ConfigurationError as exc:
            return reject("NAPCAT_ACCOUNT_INVALID", str(exc), 422)
        return supervisor.snapshot()

    async def login_result(request: Request, *, refresh: bool) -> JSONResponse:
        """同源授权页面才能读取临时扫码数据，不接受网页指定上游地址。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        try:
            result = await asyncio.to_thread(supervisor.login, refresh=refresh)
        except WebUIError as exc:
            response = reject("NAPCAT_LOGIN_UNAVAILABLE", str(exc), 409)
            response.headers["Cache-Control"] = "no-store"
            return response
        return JSONResponse(asdict(result), headers={"Cache-Control": "no-store"})

    @router.post("/napcat/login")
    async def login(request: Request) -> JSONResponse:
        """读取所属实例的扫码状态，不启动 QQ 或更换已有二维码。"""
        return await login_result(request, refresh=False)

    @router.post("/napcat/login/refresh")
    async def refresh_login(request: Request) -> JSONResponse:
        """用户显式刷新二维码，旧二维码由上游作废。"""
        return await login_result(request, refresh=True)

    @router.post("/napcat/admin", response_model=None)
    async def open_admin(request: Request) -> dict[str, bool] | JSONResponse:
        """网页只发送无参数意图，本机桌面构造地址并交给默认浏览器。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse):
            return supervisor
        notify = getattr(request.app.state, "napcat_open_login", None)
        if not supervisor.snapshot().webui_ready or notify is None:
            return reject("NAPCAT_LOGIN_UNAVAILABLE", "NapCat 登录页尚未就绪。", 409)
        notify()
        return {"accepted": True}
