"""仅桌面入口启动的可取消托管生命周期，失败不阻断管理后端。"""

import json
import re
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr, ValidationError

from agent_bot.config import RuntimeConfig
from agent_bot.napcat.configuration import ConfigurationError, configure_instance
from agent_bot.napcat.contracts import NapCatErrorCode, NapCatLogin, NapCatStatus
from agent_bot.napcat.payload import PayloadError, is_link, load_payload
from agent_bot.napcat.webui import NapCatWebUI, WebUIError
from agent_bot.onebot_config import (
    OneBotAccountConnection,
    connections_for_config,
    default_account_ws_url,
)
from agent_bot.settings import runtime_config_to_plain_values
from agent_bot.startup_settings import (
    StartupSettingsConflictError,
    StartupSettingsStore,
    StartupSettingsValidationError,
)
from agent_bot.static_config import StaticConfig


class NapCatSupervisor:
    """以活动配置观察所属 NapCat，不接管外部实例或读取 QQ 登录资料。"""

    def __init__(
        self,
        directory: Path,
        config: RuntimeConfig,
        *,
        instance_directory: Path | None = None,
        account_id: str | None = None,
        webui_port: int | None = None,
        websocket_token: SecretStr | None = None,
        connection: OneBotAccountConnection | None = None,
        scan_login: bool = False,
    ) -> None:
        """构造不创建文件、不启动线程；多账号实例拥有独立资料目录。"""
        self.directory, self.config = directory, config
        self.instance_directory = instance_directory.resolve() if instance_directory else None
        self.account_id = account_id
        self._websocket_token = websocket_token
        self._connection = connection
        self.scan_login = scan_login
        self.webui_port = webui_port or config.agent_bot_napcat_webui_port
        self._status = NapCatStatus(mode=config.agent_bot_napcat_mode)
        self._lock = threading.Lock()
        self._operation = threading.Lock()
        self._cancelled = threading.Event()
        self._thread: threading.Thread | None = None
        self.on_status: Callable[[NapCatStatus], None] | None = None
        self._webui: NapCatWebUI | None = None

    def snapshot(self) -> NapCatStatus:
        """返回不可变的非秘密状态，不暴露启动参数或配置原文。"""
        with self._lock:
            return self._status

    def login(self, *, refresh: bool = False) -> NapCatLogin:
        """访问所属实例的扫码状态；旧模式记住账号，停机后丢弃旧二维码。"""
        with self._lock:
            client = self._webui
        if client is None or not self.snapshot().webui_ready:
            raise WebUIError("NapCat 登录服务尚未就绪。")
        result = client.login(refresh=refresh)
        with self._lock:
            if client is not self._webui or not self._status.webui_ready:
                raise WebUIError("所属 NapCat 登录服务已停止。")
        return result

    def _publish(self, state: str, error: NapCatErrorCode | None = None, ready=False) -> None:
        """固定枚举事件同时用于原生通知和无秘密日志。"""
        status = NapCatStatus(self.snapshot().mode, state, ready, error)
        with self._lock:
            self._status = status
        folder = (self.instance_directory / "logs"
                  if self.instance_directory is not None else self.directory / "logs")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / "napcat.log").open("a", encoding="utf-8") as log:
                log.write(f"{state} {error or ''}\n")
        except OSError:
            # 状态仍从内存可见；日志故障不覆盖实际托管错误或阻断资源释放。
            pass
        if self.on_status is not None:
            self.on_status(status)

    def start(self, backend_url: str, *, managed: bool = False) -> None:
        """插件显式启动只改变当前实例；重复点击合并，失败后允许手动重试。"""
        with self._operation:
            if self._cancelled.is_set() or (self._thread is not None and self._thread.is_alive()):
                return
            if managed:
                with self._lock:
                    self._status = NapCatStatus(mode="managed")
            if self.snapshot().mode == "external":
                return
            if "qqbot" not in self.config.app_enabled_plugins:
                self._publish("plugin_disabled")
                return
            self._publish("starting")
            self._thread = threading.Thread(target=self._run, args=(backend_url,), daemon=True)
            self._thread.start()

    def _run(self, backend_url: str) -> None:
        """显式启动配套 Node；工作线程唯一持有 Job 和锁并统一清理。"""
        from agent_bot.desktop_settings import check_port_available
        from agent_bot.napcat.windows_process import InstanceLease, WindowsJob

        stage: NapCatErrorCode = "PAYLOAD_INVALID"
        try:
            payload = load_payload(self.directory / "runtime/napcat-node", runtime=True)
            if sys.platform != "win32":
                self._publish("failed", "PLATFORM_UNSUPPORTED")
                return
            if ((self._connection is not None and self._connection.mode == "http")
                    or (self.account_id is None and (
                        self.config.onebot_v11_ws_urls or self.config.onebot_v11_api_roots))):
                self._publish("failed", "CONFIG_CONFLICT")
                return
            stage = "INSTANCE_BUSY"
            data = self.directory / "data"
            if is_link(data) or (
                self.instance_directory is not None and is_link(self.instance_directory)
            ):
                raise OSError("Invalid instance directory")
            with ExitStack() as resources:
                instance_root = self.instance_directory or data / "napcat"
                resources.enter_context(InstanceLease(instance_root))
                stage = "PORT_UNAVAILABLE"
                check_port_available("127.0.0.1", self.webui_port)
                if self._connection is not None and self._connection.mode == "forward_ws":
                    endpoint = urlsplit(self._connection.websocket_url)
                    if (endpoint.scheme != "ws" or endpoint.hostname != "127.0.0.1"
                            or endpoint.port is None or endpoint.path not in {"", "/"}):
                        self._publish("failed", "CONFIG_CONFLICT")
                        return
                    check_port_available("127.0.0.1", endpoint.port)
                stage = "CONFIG_INVALID"
                launch = configure_instance(
                    self.directory,
                    payload,
                    self.config,
                    backend_url,
                    instance_directory=self.instance_directory,
                    webui_port=self.webui_port,
                    account_id=self.account_id,
                    websocket_token=(self._websocket_token.get_secret_value()
                                     if self._websocket_token is not None else None),
                    connection=self._connection,
                    force_scan=self.scan_login,
                )
                if self._cancelled.is_set():
                    return
                stage = "START_FAILED"
                job = WindowsJob()
                # LIFO 保证关闭所属 Job 后才释放目录锁，第二窗口不能提前接管。
                resources.callback(job.close)
                process = job.spawn(launch)
                resources.callback(process.close)
                with self._lock:
                    self._webui = NapCatWebUI(self.directory, launch.webui_port, lambda: (
                        not self._cancelled.is_set()
                        and job.owns_listener("127.0.0.1", launch.webui_port)))
                    # 保留 WebUI 的旧三参数构造兼容性，再绑定本次实例的配置根目录。
                    self._webui.instance_directory = launch.cwd
                    self._webui.account_id = self.account_id
                    self._webui.scan_only = self.scan_login
                deadline = time.monotonic() + 30
                ready = False
                auto_login_failed = False
                next_login_check = time.monotonic() + 2
                with httpx.Client(trust_env=False, timeout=0.5) as client:
                    while not self._cancelled.wait(0.2):
                        if job.active_processes() == 0:
                            self._publish("failed", "PROCESS_EXITED")
                            return
                        owns = job.owns_listener("127.0.0.1", launch.webui_port)
                        if not ready and owns:
                            try:
                                response = client.get(f"http://127.0.0.1:{launch.webui_port}/webui/")
                            except httpx.HTTPError:
                                response = None
                            # HTTP 故障也必须走下面的截止时间检查，不能无限等待。
                            if response is not None and response.status_code == 200:
                                ready = True
                                self._publish("running", ready=True)
                        if ready and not owns:
                            self._publish("failed", "WEBUI_UNAVAILABLE")
                            return
                        if not ready and time.monotonic() >= deadline:
                            self._publish("failed", "WEBUI_UNAVAILABLE")
                            return
                        if (ready and self._webui is not None
                                and self._webui.auto_login_configured
                                and self.snapshot().error_code == "AUTO_LOGIN_FAILED"):
                            self._publish("running", ready=True)
                        # 与管理页面是否打开无关；只观察至保存成功，失败则等待用户显式重试。
                        if (ready and not auto_login_failed and self._webui is not None
                                and not self._webui.auto_login_configured
                                and time.monotonic() >= next_login_check):
                            next_login_check = time.monotonic() + 2
                            try:
                                self.login()
                            except WebUIError:
                                auto_login_failed = True
                                if not self._cancelled.is_set():
                                    self._publish("running", "AUTO_LOGIN_FAILED", ready=True)
        except PayloadError:
            self._publish("failed", "PAYLOAD_INVALID")
        except ConfigurationError:
            self._publish("failed", "CONFIG_INVALID")
        except Exception:
            # 上游/OS 异常可能含路径或凭据，只公开所在阶段的固定错误码。
            self._publish("failed", stage)
        finally:
            with self._lock:
                self._webui = None
            if self._cancelled.is_set() and self.snapshot().state != "failed":
                self._publish("stopped")

    def stop(self) -> None:
        """取消准备和观察，等待工作线程在统一出口释放进程树及锁。"""
        with self._operation:
            self._cancelled.set()
            if self._thread is not None:
                self._thread.join(timeout=35)
                if self._thread.is_alive():
                    raise RuntimeError("NapCat 停止超时。")


class NapCatAccountManager:
    """总管理中的多 QQ 实例目录、端口和扫码状态管理器。"""

    _ACCOUNT_PATTERN = re.compile(r"^[1-9][0-9]{4,19}$")

    def __init__(self, directory: Path, config: RuntimeConfig) -> None:
        """只读取本地账号清单，不启动进程；账号资料按 QQ 号隔离。"""
        self.directory = directory.resolve()
        self.config = config
        # 桌面壳仍订阅聚合状态；账号详情通过管理 API 按卡片读取。
        self.on_status: Callable[[NapCatStatus], None] | None = None
        self._lock = threading.RLock()
        # 启动、重新扫码和删除串行执行，避免并发请求留下已删除账号的进程。
        self._operations = threading.RLock()
        self._instances: dict[str, NapCatSupervisor] = {}
        self._accounts = self._load_accounts()
        # 手工配置的外部 QQ 也进入账号卡片，不能只展示曾启动过本地 NapCat 的账号。
        for account_id in sorted(connections_for_config(config)):
            if account_id not in self._accounts:
                self._accounts[account_id] = {
                    "account_id": account_id, "name": account_id,
                    "port": self._next_port(), "legacy": False,
                }
        self.startup: StartupSettingsStore | None = None
        # 只给升级前唯一的旧账号保留全局凭据；新建账号不能借用这个兼容入口。
        self._legacy_account_id = (next(iter(self._accounts))
                                   if len(self._accounts) == 1
                                   and not config.onebot_v11_account_tokens
                                   and not config.onebot_v11_accounts else None)

    @property
    def has_registered_accounts(self) -> bool:
        """装配阶段只观察已读清单；无托管账号时保留旧外部单 QQ 接入方式。"""
        with self._lock:
            return bool(self._accounts)

    def token_for_account(self, account_id: str) -> SecretStr | None:
        """鉴权和实例启动共用活动凭据；保存文件不会切换当前连接。"""
        connection = self.connection_for_account(account_id)
        return connection.access_token if connection else None

    def _legacy_connection(self, config: RuntimeConfig) -> OneBotAccountConnection:
        """只有明确的旧单 QQ 可以迁移原连接，不能把全局地址复制给新增账号。"""
        account_id = self._legacy_account_id
        if account_id in config.onebot_v11_api_roots:
            return OneBotAccountConnection(
                mode="http", api_root=str(config.onebot_v11_api_roots[account_id]),
                access_token=config.onebot_v11_access_token, http_secret=config.onebot_v11_secret,
            )
        if config.onebot_v11_ws_urls:
            if len(config.onebot_v11_ws_urls) != 1:
                raise ConfigurationError("旧版正向连接无法确定 QQ 归属，请按 QQ 配置独立地址。")
            return OneBotAccountConnection(
                mode="forward_ws", websocket_url=str(next(iter(config.onebot_v11_ws_urls))),
                access_token=config.onebot_v11_access_token,
            )
        return OneBotAccountConnection(
            websocket_url=default_account_ws_url(str(config.host), config.port, account_id),
            access_token=config.onebot_v11_access_token,
        )

    def active_connections(self) -> dict[str, OneBotAccountConnection]:
        """适配器和托管实例共享同一份启动账号连接，不读取待重启的文件值。"""
        accounts = connections_for_config(self.config)
        if self._legacy_account_id and self._legacy_account_id not in accounts:
            accounts[self._legacy_account_id] = self._legacy_connection(self.config)
        return accounts

    def connection_for_account(self, account_id: str) -> OneBotAccountConnection | None:
        """根据 QQ 取活动连接；未知账号不借用任何其他账号的地址或 Token。"""
        return self.active_connections().get(account_id)

    def connection_settings(self) -> dict:
        """地址和密钥共同受启动文件版本及环境只读权限约束。"""
        if self.startup is None:
            return {"startup_revision": None, "websocket_token_read_only": True,
                    "connection_read_only": True}
        snapshot = self.startup.read()
        read_only = not {"onebot_v11_accounts", "onebot_v11_account_tokens"}.issubset(
            self.startup.editable_names,
        )
        return {
            "startup_revision": snapshot.revision,
            "websocket_token_read_only": read_only,
            "connection_read_only": read_only,
        }

    def _saved_config(self) -> RuntimeConfig:
        """组合启动文件与原运行快照，保留旧部署尚未迁移的动态接入字段。"""
        if self.startup is None:
            return self.config
        return RuntimeConfig.model_validate(
            runtime_config_to_plain_values(self.config)
            | StaticConfig.model_validate(self.startup.read().values).model_dump(),
        )

    def _configured_connections(self) -> dict[str, OneBotAccountConnection]:
        """卡片展示保存的地址与待重启状态，秘密始终不进入公开响应。"""
        config = self._saved_config()
        accounts = connections_for_config(config)
        if self._legacy_account_id and self._legacy_account_id not in accounts:
            accounts[self._legacy_account_id] = self._legacy_connection(config)
        return accounts

    def _configured_tokens(self) -> dict[str, SecretStr]:
        """兼容内部凭据观察入口，权威来源已是完整的账号连接。"""
        return {key: item.access_token for key, item in self._configured_connections().items()}

    @contextmanager
    def _edit_connection(
        self, account_id: str, token: str | None, startup_revision: str,
        changes: dict | None = None,
    ) -> Iterator[None]:
        """只合并目标 QQ 的已编辑字段；账号清单保存失败时回滚地址和秘密。"""
        if self.startup is None:
            raise StartupSettingsValidationError("当前入口不支持修改 QQ 连接配置。")
        if "onebot_v11_account_tokens" not in self.startup.editable_names:
            raise StartupSettingsValidationError("账号配置由环境变量覆盖，不能通过文件修改。")
        snapshot = self.startup.read()
        if snapshot.revision != startup_revision:
            raise StartupSettingsConflictError("启动配置已被修改，请重新加载。")
        try:
            baseline = RuntimeConfig.model_validate(
                runtime_config_to_plain_values(self.config)
                | StaticConfig.model_validate(snapshot.values).model_dump(),
            )
            accounts = connections_for_config(baseline)
            if self._legacy_account_id and self._legacy_account_id not in accounts:
                accounts[self._legacy_account_id] = self._legacy_connection(baseline)
            previous = accounts.get(account_id)
            values = previous.model_dump() if previous else {
                "mode": "reverse_ws",
                "websocket_url": default_account_ws_url(
                    str(baseline.host), baseline.port, account_id,
                ),
            }
            values.update(changes or {})
            # 切换协议只清理旧协议地址；空密钥保留，HTTP 签名须用 null 显式清除。
            if values["mode"] == "http":
                values["websocket_url"] = None
            else:
                values["api_root"] = None
                values["http_secret"] = None
            if token is not None:
                if (token == baseline.onebot_v11_access_token.get_secret_value()
                        and account_id != self._legacy_account_id):
                    raise ConfigurationError("每个 QQ 必须使用独立密钥，不能复用旧版全局 Token。")
                values["access_token"] = SecretStr(token)
            accounts[account_id] = OneBotAccountConnection.model_validate(values)
            candidate = RuntimeConfig.model_validate(
                baseline.model_dump() | {"onebot_v11_accounts": accounts},
            )
        except ValidationError as exc:
            raise ConfigurationError(
                "QQ 连接配置无效：请检查协议、账号专用地址和至少 32 字符的独立密钥。",
            ) from exc
        plain = runtime_config_to_plain_values(candidate)["onebot_v11_accounts"]
        with self.startup.edit(
            {"onebot_v11_accounts": plain}, expected_revision=startup_revision,
        ):
            yield

    def create_account(
        self, account_id: str, name: str, token: str | None, startup_revision: str,
        connection: dict | None = None,
    ) -> dict:
        """新增 QQ 时将地址、独立密钥和账号清单作为同一次事务保存。"""
        with self._lock:
            with self._edit_connection(
                account_id, token or secrets.token_urlsafe(48), startup_revision, connection,
            ):
                self.add_account(account_id, name)
            return self._summary(self._record(account_id))

    def _new_scan_connection(self) -> dict:
        """向系统申请独立本机端口，排除尚未启动的账号和 WebUI 已登记端口。"""
        used = {item["port"] for item in self._accounts.values()}
        used.update({self._next_port(), self.config.port})
        used.update(urlsplit(item.websocket_url).port
                    for item in self._configured_connections().values()
                    if item.websocket_url)
        # 系统分配端口也可能与尚未启动的持久化账号重复，冲突时重新申请。
        while True:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
                if port not in used:
                    return {"mode": "forward_ws", "websocket_url": f"ws://127.0.0.1:{port}/"}

    def create_scan_account(
        self, account_id: str, name: str, startup_revision: str, *,
        token: str | None = None, websocket_url: str | None = None,
    ) -> dict:
        """扫码账号自动生成正向 WS 和独立密钥，保存不切换当前运行连接。"""
        with self._lock:
            connection = ({"mode": "forward_ws", "websocket_url": websocket_url}
                          if websocket_url is not None else self._new_scan_connection())
            if websocket_url is not None:
                self._validate_scan_address(account_id, websocket_url)
            with self._edit_connection(
                account_id, token or secrets.token_urlsafe(48), startup_revision, connection,
            ):
                self.add_account(account_id, name, scan_login=True)
            return self._summary(self._record(account_id))

    def prepare_scan_account(self, account_id: str, startup_revision: str) -> dict:
        """用户明确启用扫码时配置正向 WS，失败回滚启动文件和账号标记。"""
        with self._lock:
            record = self._record(account_id)
            if record.get("scan_login"):
                if self.startup is None or self.startup.read().revision != startup_revision:
                    raise StartupSettingsConflictError("启动配置已被修改，请重新加载。")
                return self._summary(record)
            connection = self._new_scan_connection()
            previous = dict(record)
            token = (None if account_id in self._configured_connections()
                     else secrets.token_urlsafe(48))
            try:
                with self._edit_connection(account_id, token, startup_revision, connection):
                    record["scan_login"] = True
                    self._save_accounts()
            except Exception as exc:
                record.clear()
                record.update(previous)
                if isinstance(exc, OSError):
                    raise ConfigurationError("QQ 扫码账号配置无法保存，请检查文件权限。") from exc
                raise
            return self._summary(record)

    def update_account_token(
        self, account_id: str, token: str | None, startup_revision: str,
    ) -> dict:
        """留空保持本账号密钥；保存后由用户手动重启后端生效。"""
        with self._lock:
            record = self._record(account_id)
            with self._edit_connection(account_id, token, startup_revision):
                pass
            return self._summary(record)

    def update_account_connection(
        self, account_id: str, changes: dict, startup_revision: str,
    ) -> dict:
        """按 QQ 保存地址与凭据的局部草稿，未编辑字段从当前文件读取。"""
        with self._lock:
            record = self._record(account_id)
            changes = dict(changes)
            token = changes.pop("websocket_token", None)
            with self._edit_connection(account_id, token or None, startup_revision, changes):
                pass
            return self._summary(record)

    def _validate_scan_address(self, account_id: str, address: str) -> None:
        """托管正向 WS 仅监听本机，并与全部账号的 WS 和登录页端口隔离。"""
        try:
            endpoint = urlsplit(address)
            valid = (endpoint.scheme == "ws" and endpoint.hostname == "127.0.0.1"
                     and endpoint.port is not None and endpoint.path in {"", "/"})
        except ValueError:
            valid = False
        if not valid:
            raise ConfigurationError("托管 NapCat 正向 WS 地址必须为 ws://127.0.0.1:端口/。")
        reserved = {self.config.port, self._next_port()}
        reserved.update(record["port"] for record in self._accounts.values())
        reserved.update(urlsplit(other.websocket_url).port
                        for key, other in self._configured_connections().items()
                        if key != account_id and other.websocket_url)
        if endpoint.port in reserved:
            raise ConfigurationError("正向 WS 端口不能与管理服务或其他 QQ 的端口重复。")

    def update_account_profile(
        self, account_id: str, changes: dict, startup_revision: str,
    ) -> dict:
        """原子保存卡片已编辑字段，扫码账号只允许本机正向 NapCat WS。"""
        with self._lock:
            record = self._record(account_id)
            changes = dict(changes)
            name = changes.pop("name", record["name"]).strip()
            if not name or len(name) > 100:
                raise ConfigurationError("QQ 账号备注无效。")
            token = changes.pop("websocket_token", None)
            saved = self._configured_connections().get(account_id)
            if saved is None or saved.mode != "forward_ws" or not record.get("scan_login"):
                raise ConfigurationError("请先将此 QQ 准备为正向 WS 扫码账号。")
            self._validate_scan_address(
                account_id, changes.get("websocket_url", saved.websocket_url),
            )
            previous = dict(record)
            try:
                with self._edit_connection(account_id, token or None, startup_revision, changes):
                    record["name"] = name
                    self._save_accounts()
            except Exception as exc:
                record.clear()
                record.update(previous)
                if isinstance(exc, OSError):
                    raise ConfigurationError("QQ 账号配置无法保存，请检查文件权限。") from exc
                raise
            return self._summary(record)

    def delete_account(self, account_id: str, startup_revision: str) -> None:
        """事务删除账号和两种启动映射；只停止所属进程，保留聊天及本地资料。"""
        with self._operations:
            self._record(account_id)
            if self.startup is None:
                raise StartupSettingsValidationError("当前入口不支持删除 QQ 账号。")
            if self.startup.read().revision != startup_revision:
                raise StartupSettingsConflictError("启动配置已被修改，请重新加载。")
            if self.connection_settings()["connection_read_only"]:
                raise StartupSettingsValidationError("账号配置由环境变量覆盖，不能通过文件修改。")
            # 工作线程退出会发布聚合状态，必须在管理器锁外等待以避免互相等待。
            with self._lock:
                instance = self._instances.get(account_id)
            if instance is not None:
                try:
                    instance.stop()
                except RuntimeError as exc:
                    raise ConfigurationError("QQ 实例尚未停止，账号未删除。") from exc
            with self._lock:
                self._instances.pop(account_id, None)
                self._record(account_id)
                if self.startup is None:
                    raise StartupSettingsValidationError("当前入口不支持删除 QQ 账号。")
                if self.connection_settings()["connection_read_only"]:
                    raise StartupSettingsValidationError(
                        "账号配置由环境变量覆盖，不能通过文件修改。",
                    )
                snapshot = self.startup.read()
                if snapshot.revision != startup_revision:
                    raise StartupSettingsConflictError("启动配置已被修改，请重新加载。")
                baseline = self._saved_config()
                accounts = connections_for_config(baseline)
                if self._legacy_account_id and self._legacy_account_id not in accounts:
                    accounts[self._legacy_account_id] = self._legacy_connection(baseline)
                accounts.pop(account_id, None)
                tokens = dict(baseline.onebot_v11_account_tokens)
                tokens.pop(account_id, None)
                candidate = RuntimeConfig.model_validate(baseline.model_dump() | {
                    "onebot_v11_accounts": accounts, "onebot_v11_account_tokens": tokens,
                })
                plain = runtime_config_to_plain_values(candidate)
                previous = dict(self._accounts)
                try:
                    with self.startup.edit({
                        "onebot_v11_accounts": plain["onebot_v11_accounts"],
                        "onebot_v11_account_tokens": plain["onebot_v11_account_tokens"],
                    }, expected_revision=startup_revision):
                        self._accounts.pop(account_id)
                        self._save_accounts()
                except Exception as exc:
                    self._accounts = previous
                    # 已停止的实例不能重新启动，失败后由用户显式扫码创建新实例。
                    self._instances.pop(account_id, None)
                    if isinstance(exc, (OSError, RuntimeError)):
                        raise ConfigurationError("QQ 账号删除未完成，请重试。") from exc
                    raise
                self._instances.pop(account_id, None)
                if self._legacy_account_id == account_id:
                    self._legacy_account_id = None

    def relogin_account(self, account_id: str, backend_url: str) -> dict:
        """显式掉线重登先释放所属进程，再以扫码模式启动，不能复用旧快速登录。"""
        with self._operations:
            record = self._record(account_id)
            if not record.get("scan_login"):
                raise ConfigurationError("请先将此 QQ 准备为正向 WS 扫码账号。")
            self._scan_connection(account_id)
            with self._lock:
                current = self._instances.get(account_id)
            if current is not None:
                current.stop()
            with self._lock:
                self._instances.pop(account_id, None)
            return self.start_account(account_id, backend_url)

    @property
    def account_file(self) -> Path:
        """账号清单只保存 QQ、备注和端口，不保存 QQ 密码或 WebUI 凭据。"""
        return self.directory / "data/napcat/accounts.json"

    def _load_accounts(self) -> dict[str, dict]:
        """读取清单并兼容旧版单实例的自动登录账号。"""
        path = self.account_file
        if is_link(path) or is_link(path.parent):
            raise ConfigurationError("QQ 账号清单不能位于链接目录。")
        if path.exists():
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ConfigurationError("QQ 账号清单无法读取。") from exc
            if not isinstance(value, list):
                raise ConfigurationError("QQ 账号清单格式无效。")
            result: dict[str, dict] = {}
            ports: set[int] = set()
            for item in value:
                if not isinstance(item, dict):
                    raise ConfigurationError("QQ 账号清单格式无效。")
                account_id = item.get("account_id")
                port = item.get("port")
                name = item.get("name", account_id)
                if (
                    not isinstance(account_id, str)
                    or not self._ACCOUNT_PATTERN.fullmatch(account_id)
                    or not isinstance(port, int)
                    or isinstance(port, bool)
                    or not 1 <= port <= 65535
                    or not isinstance(name, str)
                    or not name.strip()
                    or len(name.strip()) > 100
                    or account_id in result
                    or port in ports
                    or not isinstance(item.get("legacy", False), bool)
                    or not isinstance(item.get("scan_login", False), bool)
                ):
                    raise ConfigurationError("QQ 账号清单包含无效或重复账号。")
                ports.add(port)
                result[account_id] = {
                    "account_id": account_id,
                    "name": name.strip(),
                    "port": port,
                    "legacy": bool(item.get("legacy", False)),
                    "scan_login": bool(item.get("scan_login", False)),
                }
            return result
        # 旧版只维护 data/napcat/config；发现已记住的账号时原地接管，避免重复登录。
        webui = self.directory / "data/napcat/config/webui.json"
        if is_link(webui) or is_link(webui.parent):
            raise ConfigurationError("NapCat 登录配置不能位于链接目录。")
        if webui.exists():
            try:
                data = json.loads(webui.read_text(encoding="utf-8"))
                account_id = data.get("autoLoginAccount")
            except (OSError, ValueError) as exc:
                raise ConfigurationError("NapCat 登录配置无法读取。") from exc
            if isinstance(account_id, str) and self._ACCOUNT_PATTERN.fullmatch(account_id):
                return {account_id: {
                    "account_id": account_id,
                    "name": account_id,
                    "port": self.config.agent_bot_napcat_webui_port,
                    "legacy": True,
                }}
        return {}

    def _save_accounts(self) -> None:
        """原子保存账号元数据，失败时保留上一份清单。"""
        path = self.account_file
        if is_link(self.directory / "data") or is_link(path.parent):
            raise OSError("QQ 账号清单目录不能是链接。")
        path.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(list(self._accounts.values()), ensure_ascii=False, indent=2).encode()
        from agent_bot.napcat.configuration import atomic_write

        atomic_write(path, content)

    def _next_port(self) -> int:
        """从启动配置端口开始分配未使用端口，不接受网页传入端口。"""
        used = {item["port"] for item in self._accounts.values()}
        used.update(urlsplit(item.websocket_url).port
                    for item in connections_for_config(self.config).values() if item.websocket_url)
        port = self.config.agent_bot_napcat_webui_port
        while port in used and port < 65535:
            port += 1
        if port in used:
            raise ConfigurationError("没有可用的 NapCat 登录页端口。")
        return port

    def add_account(
        self, account_id: str, name: str | None = None, *, scan_login: bool = False,
    ) -> dict:
        """登记一个 QQ 实例；只有显式启动后才创建 NapCat 进程。"""
        account_id = account_id.strip()
        label = (name or account_id).strip()
        if not self._ACCOUNT_PATTERN.fullmatch(account_id):
            raise ConfigurationError("QQ 号码格式无效。")
        if not label or len(label) > 100:
            raise ConfigurationError("QQ 账号备注无效。")
        with self._lock:
            if account_id in self._accounts:
                raise ConfigurationError("QQ 账号已经登记。")
            record = {
                "account_id": account_id,
                "name": label,
                "port": self._next_port(),
                "legacy": False,
                "scan_login": scan_login,
            }
            self._accounts[account_id] = record
            try:
                self._save_accounts()
            except OSError as exc:
                self._accounts.pop(account_id, None)
                raise ConfigurationError("QQ 账号清单无法保存。") from exc
            # 调用者可能持有启动文件事务，内部登记不再次获取该文件锁。
            return self._summary(record, self.active_connections())

    def _record(self, account_id: str) -> dict:
        """只按服务端校验过的 QQ 号码读取内部记录。"""
        with self._lock:
            record = self._accounts.get(account_id)
        if record is None:
            raise ConfigurationError("QQ 账号尚未登记。")
        return record

    def _scan_connection(self, account_id: str) -> OneBotAccountConnection:
        """扫码与机器人接入分开：已有正向连接沿用活动值，新号可先启动登录服务。"""
        active = self.connection_for_account(account_id)
        connection = (active if active is not None and active.mode == "forward_ws"
                      else self._configured_connections().get(account_id))
        if connection is None or connection.mode != "forward_ws":
            raise ConfigurationError("请先为此 QQ 配置独立的 NapCat 正向 WS。")
        return connection

    def _instance(self, record: dict) -> NapCatSupervisor:
        """按账号懒加载实例，避免读取列表时启动第三方进程。"""
        account_id = record["account_id"]
        with self._lock:
            current = self._instances.get(account_id)
            if current is None:
                root = None if record.get("legacy") else (
                    self.directory / "data/napcat/accounts" / account_id
                )
                # 新号允许先扫码；已运行账号仍沿用启动快照，不能借重登切换待重启密钥。
                connection = (self._scan_connection(account_id) if record.get("scan_login")
                              else self.connection_for_account(account_id))
                current = NapCatSupervisor(
                    self.directory,
                    self.config,
                    instance_directory=root,
                    account_id=account_id,
                    webui_port=record["port"],
                    websocket_token=connection.access_token if connection else None,
                    connection=connection,
                    scan_login=bool(record.get("scan_login")),
                )
                current.on_status = self._publish_status
                self._instances[account_id] = current
            return current

    def _publish_status(self, _status: NapCatStatus) -> None:
        """实例状态变化后通知桌面壳，但不把账号路径或凭据带出进程。"""
        callback = self.on_status
        if callback is not None:
            callback(self.snapshot())

    def _summary(
        self, record: dict, connections: dict[str, OneBotAccountConnection] | None = None,
    ) -> dict:
        """公开本 QQ 的地址、协议和状态；认证及 HTTP 签名秘密都不回填。"""
        instance = self._instances.get(record["account_id"])
        status = instance.snapshot() if instance is not None else NapCatStatus(
            mode=self.config.agent_bot_napcat_mode,
        )
        saved = (connections if connections is not None else self._configured_connections()).get(
            record["account_id"],
        )
        active = self.connection_for_account(record["account_id"])
        return {
            "account_id": record["account_id"],
            "name": record["name"],
            "port": record["port"],
            "status": status,
            "websocket_token_is_set": saved is not None,
            "websocket_token_restart_required": saved != active,
            "connection_restart_required": saved != active,
            "connection_mode": saved.mode if saved else "reverse_ws",
            "websocket_url": saved.websocket_url if saved else None,
            "api_root": saved.api_root if saved else None,
            "http_secret_is_set": bool(saved and saved.http_secret),
            "scan_login": bool(record.get("scan_login") and saved
                               and saved.mode == "forward_ws"),
        }

    def accounts(self) -> list[dict]:
        """列出所有已登记账号，读取过程不会触发启动或扫码。"""
        with self._lock:
            connections = self._configured_connections()
            return [self._summary(record, connections) for record in self._accounts.values()]

    def start_account(self, account_id: str, backend_url: str) -> dict:
        """启动本号服务；旧协议账号沿用现有连接，扫码账号才要求正向 WS。"""
        with self._operations:
            record = self._record(account_id)
            if record.get("scan_login"):
                self._scan_connection(account_id)
            else:
                # 旧账号的地址和密钥可能刚写入启动文件，必须先重启让活动快照一致。
                summary = self._summary(record)
                if summary["connection_restart_required"]:
                    raise ConfigurationError("QQ 连接配置已保存，请使用“服务 → 重启后端”后再启动。")
                if self.connection_for_account(account_id) is None:
                    raise ConfigurationError("QQ 账号连接尚未配置。")
            instance = self._instance(record)
            instance.start(backend_url, managed=True)
            return self._summary(record)

    def login_account(self, account_id: str, *, refresh: bool = False) -> NapCatLogin:
        """读取指定实例二维码，二维码只在当前管理请求中返回。"""
        record = self._record(account_id)
        return self._instance(record).login(refresh=refresh)

    def start(self, backend_url: str, *, managed: bool = False) -> None:
        """兼容旧单实例入口；没有清单时保留原目录作为待登录实例。"""
        with self._lock:
            account_id = next(iter(self._accounts), None)
        if account_id is None:
            instance = NapCatSupervisor(self.directory, self.config)
            instance.on_status = self._publish_status
            with self._lock:
                self._instances["__legacy__"] = instance
            instance.start(backend_url, managed=managed)
            return
        self.start_account(account_id, backend_url)

    def snapshot(self) -> NapCatStatus:
        """聚合旧状态接口，任一账号运行即可表示托管服务可用。"""
        with self._lock:
            states = [instance.snapshot() for instance in self._instances.values()]
        if not states:
            return NapCatStatus(mode=self.config.agent_bot_napcat_mode)
        for state in states:
            if state.state == "running":
                return state
        for state in states:
            if state.state == "starting":
                return state
        return states[0]

    def login(self, *, refresh: bool = False) -> NapCatLogin:
        """兼容旧扫码接口，操作首个已启动实例。"""
        with self._lock:
            instance = next(iter(self._instances.values()), None)
        if instance is None:
            raise WebUIError("请先添加并启动 QQ 账号。")
        return instance.login(refresh=refresh)

    def stop(self) -> None:
        """停止全部由本窗口拥有的 QQ 进程，并等待线程释放目录锁。"""
        with self._lock:
            instances = list(self._instances.values())
        for instance in instances:
            instance.stop()
