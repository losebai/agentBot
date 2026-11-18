"""桥接所属 WebUI 的扫码与缺省账号保存，管理凭据留在本机后端。"""

import hashlib
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from agent_bot.napcat.configuration import read_object
from agent_bot.napcat.contracts import NapCatLogin


def login_error_message(error: Any) -> str:
    """仅把已确认的上游错误映射为固定文案，不透传账号、凭据或任意响应原文。"""
    if error == "二维码已过期，请刷新":
        return "二维码已过期，请刷新二维码后重新扫码。"
    if isinstance(error, str) and error.startswith("登录失败: "):
        try:
            details = json.loads(error.removeprefix("登录失败: "))
        except ValueError:
            details = None
        if (isinstance(details, list) and len(details) > 1
                and isinstance(details[1], dict) and details[1].get("serverErrorCode") == 168):
            return (
                "QQ 登录被拒绝 (错误码 168)：账号存在安全风险，部分功能受限。"
                "请登录最新版手机 QQ，按提示恢复账号使用后再重新扫码。"
            )
    return "QQ 登录失败，请检查手机 QQ 的登录提示，处理后重新扫码。"


class WebUIError(ValueError):
    """固定错误消息，不公开第三方响应、密钥或二维码原文。"""


class NapCatWebUI:
    """缓存本次所属进程的短期凭据，避免二维码轮询触发登录限流。"""

    def __init__(
        self, directory: Path, port: int, owned: Callable[[], bool],
        instance_directory: Path | None = None,
    ) -> None:
        """构造不访问磁盘或网络，归属检查由进程持有者提供。"""
        self.directory, self.port, self.owned = directory, port, owned
        # 多账号实例不再共用 data/napcat；旧调用不传该参数时保持原目录布局。
        self.instance_directory = instance_directory
        self.account_id: str | None = None
        self.scan_only = False
        self._lock = threading.Lock()
        self._token = ""
        self._credential = ""
        self._expires = 0.0
        self._auto_login_configured = False

    @property
    def auto_login_configured(self) -> bool:
        """后台仅在完成缺省账号设置前观察登录，不持续覆盖用户后续修改。"""
        with self._lock:
            return self._auto_login_configured

    def _post(self, client: httpx.Client, path: str, body: dict) -> Any:
        """发送固定接口前后确认归属，不向重定向地址转交凭据。"""
        if not self.owned():
            raise WebUIError("所属 NapCat 登录服务已停止。")
        response = client.post(path, json=body)
        response.raise_for_status()
        value = response.json()
        if not self.owned():
            raise WebUIError("所属 NapCat 登录服务已停止。")
        # 固定接口的 data 分别为对象、账号字符串或保存成功的 null。
        if not isinstance(value, dict) or value.get("code") != 0 or "data" not in value:
            self._credential = ""
            raise WebUIError("NapCat 登录接口暂不可用，请刷新或打开后台管理界面。")
        return value["data"]

    def _remember_account(self, client: httpx.Client) -> None:
        """旧实例记住默认账号；扫码卡片不启用快速登录，重登仍须手机扫码。"""
        if self.scan_only:
            self._auto_login_configured = True
            return
        if self._auto_login_configured:
            return
        configured = self._post(client, "/api/QQLogin/GetQuickLoginQQ", {})
        if not isinstance(configured, str):
            raise WebUIError("NapCat 自动登录设置无法读取。")
        if not configured:
            info = self._post(client, "/api/QQLogin/GetQQLoginInfo", {})
            account = str(info.get("uin", ""))
            if not account.isdecimal() or int(account) == 0:
                raise WebUIError("已登录的 QQ 账号无法读取，未保存自动登录设置。")
            self._post(client, "/api/QQLogin/SetQuickLoginQQ", {"uin": account})
        self._auto_login_configured = True

    def login(self, *, refresh: bool = False) -> NapCatLogin:
        """获取扫码状态，旧实例首次在线记住账号；仅显式刷新时更换二维码。"""
        with self._lock:
            try:
                if not self.owned():
                    raise WebUIError("所属 NapCat 登录服务尚未就绪。")
                config_root = self.instance_directory or self.directory / "data/napcat"
                token = read_object(config_root / "config/webui.json").get("token")
                if not isinstance(token, str) or not token:
                    raise WebUIError("NapCat 后台登录配置无法读取。")
                with httpx.Client(base_url=f"http://127.0.0.1:{self.port}", trust_env=False,
                                  timeout=15 if refresh else 3, follow_redirects=False) as client:
                    # 上游凭据有效期一小时，提前续期；失败不切换协议或绕过二次验证。
                    if (not self._credential or token != self._token
                            or time.monotonic() >= self._expires):
                        auth = self._post(client, "/api/auth/login", {
                            "hash": hashlib.sha256((token + ".napcat").encode()).hexdigest(),
                        })
                        if auth.get("require2FA"):
                            raise WebUIError("请先在后台管理界面完成 NapCat 二次验证。")
                        credential = auth.get("Credential")
                        if not isinstance(credential, str) or not credential:
                            raise WebUIError("NapCat 后台认证失败。")
                        self._token, self._credential = token, credential
                        self._expires = time.monotonic() + 3000
                    client.headers["Authorization"] = f"Bearer {self._credential}"
                    data = self._post(client, "/api/QQLogin/CheckLoginStatus", {})
                    if refresh and not data.get("isLogin"):
                        self._post(client, "/api/QQLogin/RefreshQRcode", {})
                        data = self._post(client, "/api/QQLogin/CheckLoginStatus", {})
                    # 上游可能保留 qrcode_scanned，同时记录实际拒绝原因；错误必须优先。
                    if data.get("loginError"):
                        return NapCatLogin(
                            "error", message=login_error_message(data["loginError"]),
                        )
                    if data.get("isLogin") is True and data.get("coreReady") is True:
                        # 多 QQ 卡片不能把扫错账号显示为已接入；认证 Token 只属于登记号码。
                        if self.account_id is not None:
                            info = self._post(client, "/api/QQLogin/GetQQLoginInfo", {})
                            if str(info.get("uin", "")) != self.account_id:
                                raise WebUIError(
                                    "扫码账号与登记的 QQ 号码不一致，请使用本卡片的 QQ 登录。",
                                )
                        self._remember_account(client)
                if data.get("isLogin") is True and data.get("coreReady") is True:
                    return NapCatLogin("online")
                phase = data.get("loginPhase")
                # initializing 和 qrLoginAccepted 表示手机已确认，不能再要求用户确认。
                if phase in {"initializing", "reconnecting"} or data.get("qrLoginAccepted") is True:
                    return NapCatLogin("connecting")
                if phase == "qrcode_scanned":
                    return NapCatLogin("scanned")
                qr = data.get("qrcodeurl")
                if not qr:
                    return NapCatLogin("generating")
                parsed = urlsplit(qr)
                if (not isinstance(qr, str) or parsed.scheme != "https"
                        or parsed.hostname != "txz.qq.com" or parsed.username):
                    raise WebUIError("NapCat 返回的登录二维码无效。")
                return NapCatLogin("waiting", qr)
            except WebUIError:
                raise
            except (httpx.HTTPError, OSError, ValueError, TypeError, AttributeError) as exc:
                raise WebUIError("NapCat 登录信息读取失败，请刷新或打开后台管理界面。") from exc
