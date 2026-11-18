"""QQ 插件操作所属桌面 NapCat；不接受命令、路径、端口或外部实例参数。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from starlette.responses import JSONResponse

from agent_bot.napcat.configuration import ConfigurationError
from agent_bot.napcat.contracts import NapCatAccountStatus, NapCatPluginStatus, NapCatStatus
from agent_bot.napcat.webui import WebUIError
from agent_bot.onebot_config import OneBotMode
from agent_bot.startup_settings import StartupSettingsConflictError, StartupSettingsError

if TYPE_CHECKING:
    from agent_bot.napcat.supervisor import NapCatAccountManager, NapCatSupervisor


class NapCatAccountCreate(BaseModel):
    """新增账号只使用正向 NapCat WS，地址和独立密钥默认由后端生成。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    account_id: str = Field(pattern=r"^[1-9][0-9]{4,19}$")
    name: str = Field(default="", max_length=100)
    websocket_token: SecretStr | None = Field(default=None, max_length=4096)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    mode: Literal["forward_ws"] = "forward_ws"
    websocket_url: str | None = Field(default=None, max_length=2048)


class NapCatAccountConnectionUpdate(BaseModel):
    """只接收目标 QQ 的已编辑字段，空密钥保留，签名密钥 null 表示显式清除。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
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
    """编辑 QQ 卡片的备注、正向 WS 地址和本账号密钥。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    websocket_url: str | None = Field(default=None, min_length=1, max_length=2048)
    websocket_token: SecretStr | None = Field(default=None, max_length=4096)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class NapCatAccountDelete(BaseModel):
    """删除 QQ 账号时使用启动文件版本避免误删其他窗口的新配置。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    startup_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


def install_napcat_routes(router: APIRouter, provider: Callable[[], NapCatStatus]) -> None:
    """复用管理认证；本机同源页面可扫码或通知桌面用浏览器打开所属后台。"""

    def reject(code: str, message: str, status: int) -> JSONResponse:
        """错误使用固定文案，不回传 OS、配置或第三方异常正文。"""
        return JSONResponse({"code": code, "message": message}, status_code=status)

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
        # 只有真正登记了多账号的管理器才返回清单；旧单实例入口必须继续走原扫码管理。
        if (supervisor is not None and hasattr(supervisor, "accounts")
                and getattr(supervisor, "has_registered_accounts", True)):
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
        """本机同源页面登记账号，端口和资料目录由后端生成。"""
        supervisor = context(request)
        if isinstance(supervisor, JSONResponse) or not hasattr(supervisor, "create_account"):
            return supervisor if isinstance(supervisor, JSONResponse) else reject(
                "NAPCAT_MULTI_UNAVAILABLE", "当前 QQ 接入不支持本地多账号管理。", 409,
            )
        try:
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
        supervisor = context(request)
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
        supervisor = context(request)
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
        await asyncio.to_thread(
            supervisor.start, request.app.state.napcat_backend_url, managed=True,
        )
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
