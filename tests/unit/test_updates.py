"""离线验证发布清单、流式下载和原生安装边界，不连接发布站或执行安装器。"""

import hashlib
import json
import subprocess
import sys
import threading
from types import ModuleType
from unittest.mock import MagicMock, Mock

import httpx
import pytest

from agent_bot import updates
from agent_bot.updates import Release, UpdateCancelled, UpdateClient, UpdateError

PAYLOAD = b"isolated installer fixture" * 20000


def release_data(version="0.6.10"):
    """生成独立安装包的清单，版本刻意覆盖不能按字符串比较的场景。"""
    return {"version": version, "filename": f"taobot-{version}-windows-x64-Setup.exe",
            "sha256": hashlib.sha256(PAYLOAD).hexdigest()}


def test_manifest_check_uses_fixed_source_and_numeric_versions():
    """只读取固定官方站点；Windows BOM 清单可读，同版本与低版本均不升级。"""
    def request(req):
        """验证调用地址与禁缓存头，不让替身访问其他网络。"""
        assert str(req.url) == updates.RELEASE_BASE_URL + "/latest.json"
        assert req.headers["cache-control"] == "no-cache"
        return httpx.Response(200, content=b"\xef\xbb\xbf" + json.dumps(release_data()).encode())

    release = UpdateClient(transport=httpx.MockTransport(request)).check()
    assert release.newer_than("0.6.9")
    assert not release.newer_than("0.6.10")
    assert not release.newer_than("0.7.0")


@pytest.mark.parametrize("changes", [
    {"version": "0.6.11-beta"}, {"version": 123}, {"sha256": "not-a-hash"},
    {"filename": "../other.exe"}, {"filename": "https://example.invalid/other.exe"},
    {"version": "0.6.11"},
])
def test_manifest_rejects_invalid_identity(changes):
    """版本、散列和文件名必须同时匹配，不能借清单执行任意下载。"""
    with pytest.raises(UpdateError):
        Release.parse(release_data() | changes)


@pytest.mark.parametrize("response", [
    httpx.Response(200, content=b"not-json"),
    httpx.Response(200, json=[]),
    httpx.Response(503, text="private upstream details"),
    httpx.Response(302, headers={"Location": "https://example.invalid/update"}),
    httpx.Response(200, content=b" " * (64 * 1024 + 1)),
])
def test_check_failure_has_safe_error_without_fallback(response):
    """错误响应和跳转只失败一次，错误中不透出响应正文或重定向目标。"""
    request = Mock(return_value=response)
    with pytest.raises(UpdateError) as error:
        UpdateClient(transport=httpx.MockTransport(request)).check()
    assert request.call_count == 1
    assert "private upstream" not in str(error.value)
    assert "example.invalid" not in str(error.value)


def test_download_verifies_bytes_and_reports_progress(tmp_path):
    """完成后文件与清单一致，进度达到实际体积，不遗留半成品。"""
    release = Release.parse(release_data())
    progress = []

    def request(req):
        """下载只允许本次固定安装器，保持字节数与散列可核对。"""
        assert str(req.url) == updates.RELEASE_BASE_URL + "/" + release.filename
        assert req.headers["accept-encoding"] == "identity"
        return httpx.Response(200, content=PAYLOAD)

    installer = UpdateClient(transport=httpx.MockTransport(request)).download(
        release, tmp_path / "cache", cancelled=threading.Event(),
        progress=lambda received, total: progress.append((received, total)),
    )
    assert installer.read_bytes() == PAYLOAD
    assert progress[-1] == (len(PAYLOAD), len(PAYLOAD))
    assert list(installer.parent.iterdir()) == [installer]


@pytest.mark.parametrize("failure", ["hash", "empty", "length", "network", "redirect", "limit"])
def test_bad_download_preserves_existing_cache_and_removes_partial(tmp_path, failure, monkeypatch):
    """任何失败均不覆盖原缓存，更不能启动安装器；仅清理当前下载文件。"""
    release = Release.parse(release_data())
    cached = tmp_path / release.filename
    cached.write_bytes(b"previous cache")
    launched = Mock()
    monkeypatch.setattr(subprocess, "Popen", launched)
    monkeypatch.setattr(updates, "_MAX_INSTALLER_BYTES", len(PAYLOAD))

    def request(_req):
        """模拟响应损坏与断流，绝不调用网络。"""
        if failure == "network":
            raise httpx.ReadError("private network details")
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://other.invalid/file"})
        if failure == "limit":
            return httpx.Response(200, headers={"content-length": str(len(PAYLOAD) + 1)})
        if failure == "length":
            return httpx.Response(200, content=PAYLOAD,
                                  headers={"content-length": str(len(PAYLOAD) - 1)})
        return httpx.Response(200, content=b"damaged" if failure == "hash" else b"")

    with pytest.raises(UpdateError):
        UpdateClient(transport=httpx.MockTransport(request)).download(
            release, tmp_path, cancelled=threading.Event(), progress=lambda *_: None,
        )
    assert cached.read_bytes() == b"previous cache"
    assert list(tmp_path.iterdir()) == [cached]
    launched.assert_not_called()


@pytest.mark.parametrize("before_start", [True, False])
def test_cancel_download_never_installs_or_keeps_partial(tmp_path, before_start):
    """关窗取消在开始前或下载中均有效；清理本次半成品，不留下可执行文件。"""
    cancelled = threading.Event()
    if before_start:
        cancelled.set()
    request = Mock(return_value=httpx.Response(200, content=PAYLOAD))
    with pytest.raises(UpdateCancelled):
        UpdateClient(transport=httpx.MockTransport(request)).download(
            Release.parse(release_data()), tmp_path, cancelled=cancelled,
            progress=lambda *_: cancelled.set(),
        )
    assert request.call_count == (0 if before_start else 1)
    assert not list(tmp_path.iterdir())


def test_cache_write_failure_is_reported(tmp_path):
    """缓存路径不可用时明确失败，原生工作线程不会无提示地挂起。"""
    cache = tmp_path / "cache"
    cache.write_text("not a directory")
    with pytest.raises(UpdateError, match="无法写入"):
        UpdateClient().download(Release.parse(release_data()), cache,
                                cancelled=threading.Event(), progress=lambda *_: None)
    assert cache.read_text() == "not a directory"


def test_partial_network_failure_removes_written_bytes(tmp_path):
    """已经写入部分内容后断流仍清理临时文件，不能将半成品留作下次安装。"""
    class InterruptedStream(httpx.SyncByteStream):
        """只产生本地夹具字节后模拟连接中断。"""

        def __iter__(self):
            """首块足够触发一次落盘，下一块之前断开。"""
            yield PAYLOAD
            raise httpx.ReadError("fixture disconnect")

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=InterruptedStream()))
    progress = Mock()
    with pytest.raises(UpdateError, match="下载失败"):
        UpdateClient(transport=transport).download(
            Release.parse(release_data()), tmp_path, cancelled=threading.Event(),
            progress=progress,
        )
    assert progress.called
    assert not list(tmp_path.iterdir())


def desktop_installation(tmp_path, monkeypatch):
    """模拟有空格与中文的完整桌面目录，不修改真实安装登记。"""
    directory = tmp_path / "安装 目录"
    directory.mkdir()
    executable = directory / "taobot.exe"
    executable.write_bytes(b"desktop fixture")
    (directory / "taobot-cli.exe").write_bytes(b"cli fixture")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))
    return directory


def test_installer_launch_uses_verified_cache_and_original_directory(tmp_path, monkeypatch):
    """固定参数保留原目录，真实安装器负责文件占用确认，测试不执行程序。"""
    directory = desktop_installation(tmp_path, monkeypatch)
    release = Release.parse(release_data())
    installer = directory / "data" / "updates" / release.filename
    installer.parent.mkdir(parents=True)
    installer.write_bytes(PAYLOAD)
    launched = Mock()
    monkeypatch.setattr(subprocess, "Popen", launched)
    updates.launch_installer(installer, directory, release)
    arguments = launched.call_args.args[0]
    assert arguments == [str(installer.resolve()), "/NORESTART", "/SP-",
                         f"/DIR={directory.resolve()}"]
    assert launched.call_args.kwargs["cwd"] == directory
    assert "shell" not in launched.call_args.kwargs
    assert not (directory / ".env").exists()


@pytest.mark.parametrize("damage", ["modified", "outside", "missing", "source", "partial"])
def test_installer_launch_rejects_invalid_or_unsupported_target(tmp_path, monkeypatch, damage):
    """缓存被替换、目录被换或源码运行时不能执行安装器。"""
    directory = desktop_installation(tmp_path, monkeypatch)
    release = Release.parse(release_data())
    installer = directory / "data" / "updates" / release.filename
    installer.parent.mkdir(parents=True)
    installer.write_bytes(PAYLOAD)
    if damage == "modified":
        installer.write_bytes(b"modified after download")
    elif damage == "outside":
        installer = tmp_path / release.filename
        installer.write_bytes(PAYLOAD)
    elif damage == "missing":
        installer.unlink()
    elif damage == "source":
        monkeypatch.setattr(sys, "frozen", False)
    else:
        (directory / "taobot-cli.exe").unlink()
    launched = Mock()
    monkeypatch.setattr(subprocess, "Popen", launched)
    with pytest.raises(UpdateError):
        updates.launch_installer(installer, directory, release)
    launched.assert_not_called()


def test_installer_execution_failure_is_explicit(tmp_path, monkeypatch):
    """系统拒绝执行时不宣称升级成功，已有配置与缓存均保持原位。"""
    directory = desktop_installation(tmp_path, monkeypatch)
    release = Release.parse(release_data())
    installer = directory / "data" / "updates" / release.filename
    installer.parent.mkdir(parents=True)
    installer.write_bytes(PAYLOAD)
    monkeypatch.setattr(subprocess, "Popen", Mock(side_effect=PermissionError("private")))
    with pytest.raises(UpdateError, match="无法启动安装器"):
        updates.launch_installer(installer, directory, release)
    assert installer.read_bytes() == PAYLOAD


def test_desktop_menu_prevents_duplicate_dialog_and_installer(tmp_path, monkeypatch):
    """更新只从原生菜单进入；模态窗口与安装器运行期间重复点击不会另起升级。"""
    from agent_bot import desktop, desktop_settings, desktop_updates

    view = ModuleType("webview")
    menu = ModuleType("webview.menu")
    menu.Menu = lambda title, items: (title, items)
    menu.MenuAction = lambda label, action: (label, action)
    window = MagicMock()
    view.create_window = Mock(return_value=window)
    controller = Mock(closed=threading.Event())
    process = Mock()
    process.poll.side_effect = [None, 0]
    dialog, errors = Mock(), Mock()
    monkeypatch.setitem(sys.modules, "webview", view)
    monkeypatch.setitem(sys.modules, "webview.menu", menu)
    monkeypatch.setattr(desktop, "prepare_directory", lambda: tmp_path)
    monkeypatch.setattr(desktop, "DesktopController", Mock(return_value=controller))
    monkeypatch.setattr(desktop_settings, "show_error", errors)
    monkeypatch.setattr(desktop_updates, "update_dialog", dialog)

    def start(_startup, **options):
        """核对桌面会话目录，并通过菜单替身验证升级重入限制。"""
        assert options["private_mode"] is False
        assert options["storage_path"] == str(tmp_path / "data" / "webview")
        service = next(items for title, items in options["menu"] if title == "服务")
        update = next(action for label, action in service if label == "检查更新…")

        def open_dialog(*_):
            """首个窗口尚未结束时再次点击，锁必须挡住第二次窗口。"""
            if dialog.call_count == 1:
                update()
                return process
            return None

        dialog.side_effect = open_dialog
        update()
        assert dialog.call_count == 1
        update()
        assert dialog.call_count == 1
        assert errors.call_count == 1
        update()
        assert dialog.call_count == 2
        controller.closed.set()
        update()
        assert dialog.call_count == 2

    view.start = start
    assert desktop.main() == 0
    assert "js_api" not in view.create_window.call_args.kwargs
    controller.stop.assert_called_once()
