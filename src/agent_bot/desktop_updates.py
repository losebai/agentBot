"""桌面原生在线升级窗口，网络任务不阻塞界面，也不丢弃管理页面草稿。"""

from __future__ import annotations

import queue
import subprocess
import threading
import webbrowser
from pathlib import Path
from typing import Any

from agent_bot import __version__
from agent_bot.updates import (
    RELEASE_BASE_URL,
    Release,
    UpdateCancelled,
    UpdateClient,
    UpdateError,
    can_install,
    launch_installer,
    version_tuple,
)


def update_dialog(window: Any, directory: Path) -> subprocess.Popen[bytes] | None:
    """所属原生 UI 线程显示更新状态，下载关闭即可取消，安装仍由固定安装器确认。"""
    from System import Func, Object
    from System.Drawing import Point, Size
    from System.Windows.Forms import (
        Button,
        DialogResult,
        Form,
        FormBorderStyle,
        FormStartPosition,
        Label,
        LinkLabel,
        MessageBox,
        MessageBoxButtons,
        ProgressBar,
        ProgressBarStyle,
        Timer,
    )

    installer_process: subprocess.Popen[bytes] | None = None

    def show() -> None:
        """工作线程仅写消息队列，定时器统一更新控件，关窗后不再跨线程访问窗口。"""
        events: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        cancelled = threading.Event()
        client = UpdateClient()
        release: Release | None = None
        form, timer = Form(), Timer()
        form.Text = "taobot 在线升级"
        form.ClientSize = Size(530, 310)
        form.FormBorderStyle = FormBorderStyle.FixedDialog
        form.StartPosition = FormStartPosition.CenterParent
        form.ShowInTaskbar = False
        form.MaximizeBox, form.MinimizeBox = False, False
        version = Label()
        version.Text = f"当前版本：{__version__}"
        version.Location, version.Size = Point(20, 20), Size(490, 25)
        status = Label()
        status.Text = "正在检查官方发布站…"
        status.Location, status.Size = Point(20, 55), Size(490, 55)
        bar = ProgressBar()
        bar.Location, bar.Size = Point(20, 115), Size(490, 20)
        bar.Style = ProgressBarStyle.Marquee
        note = Label()
        note.Text = ("升级前请备份数据库与媒体，并保存页面修改。\n"
                     "安装器提示时关闭旧窗口；安装完成后重新打开 taobot。\n"
                     "原位升级保留配置与运行数据，不自动重启系统。")
        note.Location, note.Size = Point(20, 150), Size(490, 65)
        guide = LinkLabel()
        guide.Text = "查看此版本升级说明"
        guide.Location, guide.Size = Point(20, 225), Size(230, 25)
        guide.Enabled = False
        action, close = Button(), Button()
        action.Text, action.Enabled = "下载并升级", False
        action.Location, action.Size = Point(280, 265), Size(130, 28)
        close.Text = "关闭"
        close.Location, close.Size = Point(425, 265), Size(85, 28)
        for control in (version, status, bar, note, guide, action, close):
            form.Controls.Add(control)

        def check() -> None:
            """发布站不可用时保留现有服务，允许用户在原窗口重新检查。"""
            try:
                events.put(("checked", client.check()))
            except UpdateError as exc:
                events.put(("error", str(exc)))

        def download() -> None:
            """下载绑定已确认的版本与散列，站点清单变更不能偷换目标版本。"""
            assert release is not None
            try:
                installer = client.download(
                    release, directory / "data" / "updates", cancelled=cancelled,
                    progress=lambda received, total: events.put(("progress", (received, total))),
                )
                events.put(("downloaded", installer))
            except UpdateCancelled:
                pass
            except UpdateError as exc:
                events.put(("error", str(exc)))

        def start_check(*_: Any) -> None:
            """每次重试清空目标版本，禁止沿用失败检查之前的安装意图。"""
            nonlocal release
            release = None
            status.Text = "正在检查官方发布站…"
            bar.Style = ProgressBarStyle.Marquee
            action.Enabled, guide.Enabled = False, False
            threading.Thread(target=check, daemon=True).start()

        def install(*_: Any) -> None:
            """用户确认中断服务和备份责任后才下载，取消不启动安装器。"""
            if release is None:
                start_check()
                return
            if MessageBox.Show(
                form, f"从 {__version__} 升级到 {release.version}？\n\n" + note.Text,
                "确认在线升级", MessageBoxButtons.YesNo,
            ) != DialogResult.Yes:
                return
            action.Enabled = False
            close.Text = "取消下载"
            status.Text = "正在下载安装包…"
            bar.Style = ProgressBarStyle.Marquee
            threading.Thread(target=download, daemon=True).start()

        def open_guide(*_: Any) -> None:
            """只打开已校验版本的官方说明，链接不携带本机配置或凭据。"""
            if release is not None:
                webbrowser.open(f"{RELEASE_BASE_URL}/UPGRADE-{release.version}.md")

        def poll(*_: Any) -> None:
            """所有 UI 状态转换在原生线程发生，窗口关闭后不消费下载完成事件。"""
            nonlocal release, installer_process
            while not events.empty() and not cancelled.is_set():
                kind, payload = events.get_nowait()
                if kind == "checked":
                    release = payload
                    version.Text = f"当前版本：{__version__}    最新版本：{release.version}"
                    bar.Style, bar.Value = ProgressBarStyle.Blocks, 0
                    guide.Enabled = True
                    if release.newer_than(__version__):
                        status.Text = "发现新版本，可下载并打开安装器升级。"
                        action.Text = "下载并升级"
                        action.Enabled = can_install(directory)
                        if not action.Enabled:
                            status.Text = ("发现新版本。当前为源码或 wheel 运行，"
                                           "请使用原安装方式升级。")
                    elif version_tuple(release.version) == version_tuple(__version__):
                        status.Text = "当前已是最新版本。"
                    else:
                        status.Text = "本机版本高于发布站版本，保留当前版本，不降级。"
                elif kind == "progress":
                    received, total = payload
                    amount = f"{received / 1024 / 1024:.1f} MB"
                    if total:
                        bar.Style = ProgressBarStyle.Blocks
                        bar.Value = min(100, received * 100 // total)
                        amount += f" / {total / 1024 / 1024:.1f} MB"
                    status.Text = "正在下载并校验：" + amount
                elif kind == "downloaded":
                    assert release is not None
                    try:
                        installer_process = launch_installer(payload, directory, release)
                    except (UpdateError, OSError) as exc:
                        message = str(exc) if isinstance(exc, UpdateError) else "无法读取安装包。"
                        events.put(("error", message))
                    else:
                        form.Close()
                        return
                elif kind == "error":
                    status.Text = payload
                    bar.Style, bar.Value = ProgressBarStyle.Blocks, 0
                    close.Text = "关闭"
                    action.Text, action.Enabled = "重新检查", True
                    release = None
                    guide.Enabled = False

        def closed(*_: Any) -> None:
            """关闭立即撤销安装意图，网络读取在有限超时内结束并清理临时文件。"""
            cancelled.set()
            timer.Stop()

        action.Click += install
        close.Click += lambda *_: form.Close()
        guide.LinkClicked += open_guide
        form.Shown += start_check
        form.FormClosed += closed
        form.CancelButton = close
        timer.Interval = 100
        timer.Tick += poll
        try:
            timer.Start()
            form.ShowDialog(window.native)
        finally:
            cancelled.set()
            timer.Dispose()
            form.Dispose()

    window.native.Invoke(Func[Object](show))
    return installer_process
