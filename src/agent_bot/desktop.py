"""Windows 桌面壳统一托管机器人与独立智能体，分别管理两个服务的生命周期。"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from agent_bot.napcat.desktop_ui import NapCatDesktopState

_READY = "AGENT_BOT_DESKTOP_READY "
_STAGE = "AGENT_BOT_DESKTOP_STAGE "
_ERROR = "AGENT_BOT_DESKTOP_ERROR "
_NAPCAT = "AGENT_BOT_NAPCAT_STATE "
_NAPCAT_LOGIN = "AGENT_BOT_NAPCAT_OPEN_LOGIN"


def prepare_directory() -> Path:
    """冻结程序以 EXE 所在目录读取配置和保存数据，源码入口保留当前目录。"""
    if getattr(sys, "frozen", False):
        os.chdir(Path(sys.executable).resolve().parent)
    return Path.cwd()


class BackendProcess:
    """通过私有标准输入管道管理本窗口启动的后端，不接管其他服务。"""

    def __init__(
        self, command: list[str], directory: Path, log_path: Path, *,
        desktop_handshake: bool = False,
    ) -> None:
        """登记启动路径；构造时不启动服务、不创建业务数据。"""
        self.command = command
        self.directory = directory
        self.log_path = log_path
        self._log_day = date.today
        from agent_bot.napcat.desktop_ui import NapCatDesktopState

        self.napcat_state = NapCatDesktopState()
        self.on_napcat_login: Callable[[], None] | None = None
        self.desktop_handshake = desktop_handshake
        self.job = None
        self.process: subprocess.Popen[str] | None = None
        self.url: str | None = None
        self.stage = "加载后端组件"
        self.error: str | None = None
        self._started_at = 0.0
        self._ready = threading.Event()
        self.finished = threading.Event()

    def start(self) -> None:
        """生产后端先加入所属 Job 再握手，普通测试子进程保留直接启动。"""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._started_at = time.monotonic()
        self.process = subprocess.Popen(
            self.command, cwd=self.directory,
            env=os.environ | {
                "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
                "PYINSTALLER_RESET_ENVIRONMENT": "1",
            },
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if self.desktop_handshake:
            from agent_bot.napcat.windows_process import WindowsJob

            try:
                self.job = WindowsJob()
                self.job.assign(self.process.pid)
                self.process.stdin.write("G")
                self.process.stdin.flush()
            except Exception:
                self.process.terminate()
                self.process.wait(timeout=5)
                if self.job is not None:
                    self.job.close()
                raise RuntimeError("后端进程隔离失败，已停止启动。") from None
        threading.Thread(target=self._read_output, daemon=True).start()

    def _read_output(self) -> None:
        """私有通知不落盘，普通输出按本地日期追加，跨午夜切换日志文件。"""
        assert self.process is not None and self.process.stdout is not None
        log = None
        active_path = None
        try:
            with self.process.stdout:
                for line in self.process.stdout:
                    if line.strip() == _NAPCAT_LOGIN:
                        if self.on_napcat_login is not None and self.napcat_snapshot().webui_ready:
                            # 原生提示等待用户期间仍须持续读取后端状态及退出通知。
                            threading.Thread(target=self.on_napcat_login, daemon=True).start()
                        continue
                    if line.startswith(_NAPCAT):
                        from pydantic import ValidationError

                        from agent_bot.napcat.desktop_ui import NapCatDesktopState

                        try:
                            self.napcat_state = NapCatDesktopState.model_validate_json(
                                line.removeprefix(_NAPCAT))
                        except ValidationError:
                            # 畸形私有通知不落盘，避免未知字段把秘密带入日志。
                            pass
                        continue
                    day_path = self.daily_log_path()
                    if day_path != active_path:
                        if log is not None:
                            log.close()
                        log = day_path.open("a", encoding="utf-8")
                        active_path = day_path
                    log.write(line)
                    log.flush()
                    if line.startswith(_READY):
                        self.url = line.removeprefix(_READY).strip()
                        self._ready.set()
                    elif line.startswith(_STAGE):
                        self.stage = json.loads(line.removeprefix(_STAGE))
                    elif line.startswith(_ERROR):
                        # 仅接受后端专用通道中已脱敏的错误，不把日志或 traceback 展示到页面。
                        self.error = json.loads(line.removeprefix(_ERROR))
        finally:
            if log is not None:
                log.close()
            self.process.wait()
            if self.job is not None:
                self.job.close()
            self.napcat_state = self.napcat_snapshot()
            self.finished.set()
            self._ready.set()

    def daily_log_path(self) -> Path:
        """按桌面机器的本地日期分文件；同一天重启继续追加原文件。"""
        return self.log_path.with_name(
            f"{self.log_path.stem}-{self._log_day():%Y-%m-%d}{self.log_path.suffix}",
        )

    def napcat_snapshot(self) -> NapCatDesktopState:
        """后端退出立即撤销登录就绪，覆盖输出线程尚未处理退出通知的间隙。"""
        state = self.napcat_state
        if self.process is None or self.process.poll() is not None:
            return state.model_copy(update={"state": "stopped", "webui_ready": False})
        return state

    def wait_ready(
        self, timeout: float = 60, *, on_status: Callable[[str], None] | None = None,
        cancelled: threading.Event | None = None,
    ) -> str:
        """从进程启动时计时并同步阶段，配置失败不再只给出泛化的等待提示。"""
        previous = None
        while True:
            if cancelled is not None and cancelled.is_set():
                raise RuntimeError("后端启动已取消。")
            if on_status is not None and self.stage != previous:
                previous = self.stage
                on_status(self.stage)
            if self._ready.is_set():
                break
            remaining = timeout - (time.monotonic() - self._started_at)
            if remaining <= 0:
                raise RuntimeError(f"后端启动超时，停在：{self.stage}。请检查配置与日志。")
            self._ready.wait(min(remaining, 0.2))
        if self.finished.is_set() or self.url is None:
            raise RuntimeError(
                f"后端启动失败：{self.error}"
                if self.error else "后端启动失败，请检查配置、数据库初始化和端口占用。"
            )
        return self.url

    def stop(self) -> None:
        """先关闭管道触发正常停机，卡住时只终止本窗口持有的子进程。"""
        if self.process is None:
            return
        if self.process.stdin is not None:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)
        self.finished.wait(timeout=2)


class DesktopController:
    """串行管理同级机器人和智能体，旧进程退出通知不能覆盖新实例的界面。"""

    def __init__(
        self, directory: Path, command: list[str], show_status: Callable[[str], None],
        open_url: Callable[[str], None], *, agent_command: list[str] | None = None,
    ) -> None:
        """注入窗口操作，进程管理不依赖原生 GUI，便于验证实际子进程生命周期。"""
        self.directory, self.command = directory, command
        self.show_status, self.open_url = show_status, open_url
        self.closed = threading.Event()
        self.backend: BackendProcess | None = None
        self.agent: BackendProcess | None = None
        self.agent_command = agent_command
        self.on_napcat_login: Callable[[BackendProcess], None] | None = None
        self._operation = threading.Lock()

    def _start_agent(self) -> None:
        """调用方持有操作锁，智能体与机器人是同级进程，分别拥有退出管道和Job。"""
        if self.agent_command is None:
            return
        if (self.agent is not None and self.agent.process is not None
                and self.agent.process.poll() is None and self.agent.url):
            return
        self.show_status("正在启动独立智能体服务…")
        agent = BackendProcess(
            self.agent_command, self.directory, self.directory / "logs" / "desktop-agent.log",
            desktop_handshake=(sys.platform == "win32"
                               and "--desktop-agent-child" in self.agent_command),
        )
        self.agent = agent
        try:
            agent.start()
            agent.wait_ready(on_status=lambda stage: self.show_status(
                f"正在启动独立智能体服务…\n{stage}"), cancelled=self.closed)
        except (OSError, RuntimeError) as error:
            agent.stop()
            # RuntimeError 来自私有脱敏通道；操作系统异常可能含路径，统一显示日志入口。
            detail = str(error) if isinstance(error, RuntimeError) else "无法创建服务进程。"
            raise RuntimeError(
                f"智能体服务启动失败：{detail}\n详情：logs/{agent.daily_log_path().name}"
            ) from None
        if not self.closed.is_set():
            threading.Thread(target=self._watch_agent, args=(agent,), daemon=True).start()

    def _open_agent(self) -> bool:
        """只访问本窗口所属且仍存活的智能体地址，不能跳转到其他实例。"""
        agent = self.agent
        if (not self.closed.is_set() and agent is not None and agent.url
                and agent.process is not None and agent.process.poll() is None):
            self.open_url(agent.url)
            return True
        return False

    def show_agent(self) -> None:
        """原生菜单切换工作台，不通过网页开放通用进程控制。"""
        with self._operation:
            if not self.closed.is_set() and not self._open_agent():
                self.show_status("智能体服务未运行，请使用“服务 → 重启智能体服务”。")

    def show_robot(self) -> None:
        """停止机器人后保留桌面入口，用户可显式恢复服务。"""
        with self._operation:
            if self.closed.is_set():
                return
            backend = self.backend
            if (backend and backend.url and backend.process
                    and backend.process.poll() is None):
                self.open_url(backend.url)
            else:
                self.show_status("机器人服务已停止，可从服务菜单重启后端或切换智能体工作台。")

    def stop_robot(self) -> None:
        """只回收机器人及其QQ子进程，智能体继续执行且保持原PID。"""
        with self._operation:
            if self.closed.is_set():
                return
            backend, self.backend = self.backend, None
            if backend is not None:
                backend.stop()
            if not self._open_agent():
                self.show_status("机器人服务已停止，智能体服务未运行。")

    def restart_agent(self) -> None:
        """独立重启智能体，机器人连接不随之重建；失败明确留在桌面状态页。"""
        with self._operation:
            if self.closed.is_set():
                return
            old, self.agent = self.agent, None
            if old is not None:
                old.stop()
            try:
                self._start_agent()
                self._open_agent()
            except RuntimeError as error:
                if not self.closed.is_set():
                    self.show_status(str(error))

    def _watch_agent(self, agent: BackendProcess) -> None:
        """智能体意外退出明确报告，不能让机器人仍在线掩盖自主循环已停止。"""
        agent.finished.wait()
        with self._operation:
            if not self.closed.is_set() and self.agent is agent:
                self.show_status("智能体服务已停止，请使用“服务 → 重启智能体服务”。\n"
                                 f"详情：logs/{agent.daily_log_path().name}")

    def restart(self, port: int | None = None) -> None:
        """先验证和保存新端口，再停止旧后端，整个交接只允许一个操作进行。"""
        from agent_bot.desktop_settings import check_port_available, connection_settings, save_port

        if not self._operation.acquire(blocking=False):
            raise ValueError("后端正在启动或重启，请稍后再试。")
        try:
            if self.closed.is_set():
                return
            try:
                self._start_agent()
            except RuntimeError as error:
                if not self.closed.is_set():
                    self.show_status(str(error))
                return
            if port is not None:
                host, port = connection_settings(self.directory, port_override=port)
                current = self.backend
                owns_port = (
                    current is not None and current.url is not None
                    and current.process is not None and current.process.poll() is None
                    and urlsplit(current.url).port == port
                )
                if not owns_port:
                    check_port_available(host, port)
                save_port(self.directory, port)
            self.show_status("正在重启后端…" if self.backend else "正在启动服务…")
            old, self.backend = self.backend, None
            if old is not None:
                old.stop()
            if self.closed.is_set():
                return
            backend = BackendProcess(
                self.command, self.directory, self.directory / "logs" / "desktop-backend.log",
                desktop_handshake=sys.platform == "win32" and any(
                    flag in self.command for flag in ("--desktop-child", "--desktop-managed-child")
                ),
            )
            self.backend = backend
            if self.on_napcat_login is not None:
                backend.on_napcat_login = lambda: self.on_napcat_login(backend)
            try:
                backend.start()
                url = backend.wait_ready(
                    on_status=lambda stage: self.show_status(f"正在启动服务…\n{stage}"),
                    cancelled=self.closed,
                )
                if not self.closed.is_set():
                    self.open_url(url)
                    threading.Thread(target=self._watch, args=(backend,), daemon=True).start()
            except (OSError, RuntimeError) as exc:
                backend.stop()
                if not self.closed.is_set():
                    message = str(exc) if isinstance(exc, RuntimeError) else "无法启动后端进程。"
                    self.show_status(
                        f"{message}\n可通过“服务”菜单修改端口或重启后端。\n"
                        f"详情：logs/{backend.daily_log_path().name}",
                    )
        finally:
            self._operation.release()

    def _watch(self, backend: BackendProcess) -> None:
        """仅当前进程的意外退出可改变界面，正常重启时忽略旧实例结束通知。"""
        backend.finished.wait()
        with self._operation:
            if not self.closed.is_set() and self.backend is backend:
                if not self._open_agent():
                    self.show_status("后端已停止，可通过“服务”菜单重新启动。\n"
                                     f"详情：logs/{backend.daily_log_path().name}")

    def stop(self) -> None:
        """退出桌面才统一停止两个同级进程，任一停止失败也必须回收另一个。"""
        self.closed.set()
        with self._operation:
            try:
                if self.backend is not None:
                    self.backend.stop()
            finally:
                if self.agent is not None:
                    self.agent.stop()


def serve(app: Any, host: str, port: int, *, napcat: Any = None) -> None:
    """监听后向 QQ 插件开放所属托管入口，停机先释放 QQ 再关闭业务资源。"""
    import uvicorn

    class DesktopServer(uvicorn.Server):
        """监听成功后通知桌面进程，复用 uvicorn 的启动与退出实现。"""

        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            """应用 lifespan 与监听全部完成后才允许窗口加载前端。"""
            await super().startup(sockets=sockets)
            if self.started:
                address = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
                if ":" in address:
                    address = f"[{address}]"
                actual_port = (self.servers[0].sockets[0].getsockname()[1] if port == 0 else port)
                url = f"http://{address}:{actual_port}/"
                print(f"{_READY}{url}", flush=True)
                if napcat is not None:
                    app.state.napcat_backend_url = url

        async def shutdown(self, sockets=None) -> None:
            """先停止第三方进程，防止业务资源释放后继续接收消息。"""
            if napcat is not None:
                await asyncio.to_thread(napcat.stop)
            await super().shutdown(sockets=sockets)

    server = DesktopServer(uvicorn.Config(app, host=host, port=port, log_level="info"))

    def watch_parent() -> None:
        """EOF 同时覆盖正常关窗和桌面进程异常退出，不开放额外控制端口。"""
        sys.stdin.read(1)
        server.should_exit = True

    threading.Thread(target=watch_parent, daemon=True).start()
    server.run()


def run_backend(*, autonomy: bool = False, external_autonomy: bool = False) -> int:
    """两个桌面子进程共用首次初始化；智能体先启动，机器人禁用重复循环。"""
    # 冻结解释器可能忽略 PYTHONIOENCODING，明确匹配父进程的 UTF-8 日志解码。
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)
    # 所属父进程完成 Job 归属后才允许初始化和派生第三方进程。
    if sys.platform == "win32" and sys.stdin.read(1) != "G":
        return 1
    print(_STAGE + json.dumps("加载后端组件"), flush=True)
    from agent_bot.admin.config import AdminConfig
    from agent_bot.bootstrap import load_startup_settings
    from agent_bot.cli_errors import describe_config_error
    from agent_bot.first_run import FirstRunError, prepare_first_run
    from agent_bot.settings import SettingsError

    try:
        print(_STAGE + json.dumps("检查首次启动配置"), flush=True)
        enable_managed = False
        # 仅全新桌面安装自动选择托管，已有部署不因添加运行资源而改变连接。
        if (not any(Path(name).exists() for name in (".env", ".env.prod"))
                and Path("runtime/napcat-node").exists()):
            # 载荷校验属于托管启动阶段；损坏资源不能阻止管理后端提供诊断。
            enable_managed = True
        prepare_first_run(Path.cwd(), enable_managed_napcat=enable_managed)
        print(_STAGE + json.dumps("读取启动配置和数据库"), flush=True)
        admin = AdminConfig.from_environment()
        stored = load_startup_settings()
    except FirstRunError as exc:
        print(_ERROR + json.dumps(str(exc)), flush=True)
        return 1
    except (ValueError, SettingsError) as exc:
        print(_ERROR + json.dumps(describe_config_error(exc)), flush=True)
        return 1
    if autonomy:
        from agent_bot.autonomy.host import create_host

        print(_STAGE + json.dumps("启动独立智能体和任务循环"), flush=True)
        # 系统分配本机空闲端口，监听完成后通过私有就绪管道告知桌面，不改写机器人PORT。
        serve(create_host(local_only=False), "127.0.0.1", 0)
        return 0
    print(_STAGE + json.dumps("装配机器人和管理接口"), flush=True)
    from dataclasses import asdict

    from agent_bot.application import create_application
    from agent_bot.napcat.supervisor import NapCatAccountManager

    napcat = NapCatAccountManager(Path.cwd(), stored.config)

    def notify_napcat(status) -> None:
        """私有通知只包含经过固定契约约束的状态与本次活动端口。"""
        print(_NAPCAT + json.dumps(asdict(status) | {
            "webui_port": stored.config.agent_bot_napcat_webui_port}), flush=True)

    napcat.on_status = notify_napcat
    app = create_application(stored, admin, napcat=napcat)
    app.state.runtime.autonomy_enabled = not external_autonomy

    def request_login() -> None:
        """插件只发送固定后台打开意图，URL 和密钥由所属父进程处理。"""
        print(_NAPCAT_LOGIN, flush=True)

    app.state.napcat_open_login = request_login
    print(_STAGE + json.dumps("准备数据库和队列"), flush=True)
    serve(app, str(stored.config.host), stored.config.port, napcat=napcat)
    return 0


@lru_cache(maxsize=1)
def status_icon() -> str:
    """内嵌随程序分发的图标，后端未启动时也可显示且无需重复读取。"""
    icon = Path(__file__).with_name("desktop_icon.ico")
    if not icon.is_file():
        # 源码开发直接复用图标资产；wheel 与 EXE 由打包规则放入包目录。
        icon = Path(__file__).resolve().parents[2] / "assets/desktop/agentbot-icon-v2.ico"
    return "data:image/x-icon;base64," + base64.b64encode(icon.read_bytes()).decode("ascii")


def status_page(message: str) -> str:
    """图标与状态文字整体居中；脱敏错误转义后显示，后端未启动也可独立渲染。"""
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>taobot</title><style>'
        '*{box-sizing:border-box}body{font:16px system-ui;margin:0;color:#303030;'
        'background:#fafafa;min-height:100vh;display:grid;place-items:center;padding:32px}'
        'main{display:flex;flex-direction:column;align-items:center;text-align:center;'
        'max-width:560px;width:100%;gap:20px}'
        'img{width:96px;height:96px;object-fit:contain}'
        'p{margin:0;line-height:1.8;white-space:pre-wrap;overflow-wrap:anywhere}</style>'
        f'<body><main><img src="{status_icon()}" alt="taobot">'
        f'<p role="status" aria-live="polite">{html.escape(message)}</p></main></body></html>'
    )


def main() -> int:
    """一次启动托管两个服务及原生升级，QQ 插件通过私有通知请求所属登录窗口。"""
    import webview
    from webview.menu import Menu, MenuAction

    from agent_bot.desktop_settings import (
        connection_settings,
        port_dialog,
        show_error,
    )

    directory = prepare_directory()
    command = (
        [str(directory / "taobot-cli.exe"), "--desktop-managed-child"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "agent_bot.desktop", "--desktop-managed-child"]
    )
    agent_command = [*command[:-1], "--desktop-agent-child"]
    window = webview.create_window(
        "taobot", html=status_page("正在启动服务…"), width=1280, height=860,
        min_size=(800, 600), text_select=True,
    )

    def show_status(message: str) -> None:
        """显示已脱敏状态，关闭窗口后不再操作 WebView。"""
        if not controller.closed.is_set():
            window.load_html(status_page(message))

    controller = DesktopController(
        directory, command, show_status, window.load_url, agent_command=agent_command,
    )
    update_operation = threading.Lock()
    update_installer: subprocess.Popen[bytes] | None = None
    def open_plugin_login(backend: BackendProcess) -> None:
        """忽略旧后端通知，关窗或重启期间禁止打开失去归属的后台。"""
        from agent_bot.napcat.desktop_ui import NapCatDesktopState, open_login

        def current() -> NapCatDesktopState:
            """每次读取同时确认所属实例和窗口仍有效。"""
            if controller.closed.is_set() or controller.backend is not backend:
                return NapCatDesktopState()
            return backend.napcat_snapshot()

        open_login(window, directory, current)

    controller.on_napcat_login = open_plugin_login

    def close_windows() -> None:
        """主窗口关闭后拒绝晚到的后台打开通知，系统浏览器不归本进程管理。"""
        controller.closed.set()

    window.events.closed += close_windows

    def restart() -> None:
        """原生菜单在工作线程调用，重启期间不阻塞窗口事件循环。"""
        try:
            controller.restart()
        except ValueError as exc:
            if not controller.closed.is_set():
                show_error(window, str(exc))

    def change_port() -> None:
        """弹窗保存仅开放端口字段，文件错误不会回显配置或中断当前服务。"""
        try:
            try:
                _, current = connection_settings(directory)
            except ValueError:
                # 无效端口导致启动失败时，仍允许用户用表单修复。
                current = 8080
            port = port_dialog(window, current)
            if port is not None:
                controller.restart(port=port)
        except ValueError as exc:
            if not controller.closed.is_set():
                show_error(window, str(exc))
        except OSError:
            if not controller.closed.is_set():
                show_error(window, "端口保存失败，请检查启动配置文件的写入权限。")

    def check_updates() -> None:
        """原生更新窗口不开放 JS 桥接；重复点击仅保留本窗口的一次升级流程。"""
        nonlocal update_installer

        from agent_bot.desktop_updates import update_dialog

        if controller.closed.is_set() or not update_operation.acquire(blocking=False):
            return
        try:
            if update_installer is not None and update_installer.poll() is None:
                show_error(window, "升级安装器仍在运行，请先完成或取消安装。")
                return
            update_installer = update_dialog(window, directory)
        finally:
            update_operation.release()

    try:
        # 使用独立的 WebView2 配置目录，使管理会话在关闭本窗口后仍可恢复。
        webview.start(restart, gui="edgechromium", private_mode=False,
                      storage_path=str(directory / "data" / "webview"), menu=[
            Menu("服务", [
                MenuAction("重启后端", restart), MenuAction("修改端口…", change_port),
                MenuAction("停止机器人服务(保留智能体)", controller.stop_robot),
                MenuAction("机器人管理", controller.show_robot),
                MenuAction("智能体工作台", controller.show_agent),
                MenuAction("重启智能体服务", controller.restart_agent),
                MenuAction("检查更新…", check_updates),
            ]),
        ])
    finally:
        controller.stop()
    return 0


if __name__ == "__main__":
    prepare_directory()
    if sys.argv[1:] in (["--desktop-child"], ["--desktop-managed-child"],
                       ["--desktop-agent-child"]):
        raise SystemExit(run_backend(
            autonomy=sys.argv[1] == "--desktop-agent-child",
            external_autonomy=sys.argv[1] == "--desktop-managed-child",
        ))
    raise SystemExit(main())
