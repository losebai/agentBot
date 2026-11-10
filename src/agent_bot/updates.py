"""从固定发布站检查版本并校验 Windows 安装包，不提供远程进程控制能力。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

RELEASE_BASE_URL = "https://public.loserbai.cn/agentbot"
_MAX_MANIFEST_BYTES = 64 * 1024
_MAX_INSTALLER_BYTES = 2 * 1024 * 1024 * 1024


class UpdateError(ValueError):
    """只向原生界面提供明确错误，不回显网络响应或本机环境变量。"""


class UpdateCancelled(UpdateError):
    """用户关闭更新窗口时终止下载，不能继续执行安装器。"""


def version_tuple(value: str) -> tuple[int, ...]:
    """按三段数字比较发布版本，拒绝无效版本和预发布标记。"""
    if not re.fullmatch(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}", value):
        raise UpdateError("发布版本格式无效，应为主版本.次版本.修订号。")
    return tuple(map(int, value.split(".")))


@dataclass(frozen=True)
class Release:
    """清单仅能引用当前版本的固定安装器，不能指定其他地址或命令。"""

    version: str
    filename: str
    sha256: str

    @classmethod
    def parse(cls, payload: object) -> Release:
        """校验公开清单的版本、文件白名单和散列，不信任服务端文件路径。"""
        if not isinstance(payload, dict) or not all(
            isinstance(payload.get(key), str) for key in ("version", "filename", "sha256")
        ):
            raise UpdateError("发布清单缺少有效的版本、文件名或 SHA256。")
        version_tuple(payload["version"])
        if (payload["filename"] != f'taobot-{payload["version"]}-windows-x64-Setup.exe'
                or not re.fullmatch(r"[0-9a-fA-F]{64}", payload["sha256"])):
            raise UpdateError("发布清单的安装器名称或 SHA256 无效。")
        return cls(payload["version"], payload["filename"], payload["sha256"].lower())

    def newer_than(self, current: str) -> bool:
        """相同或较旧的远端版本不能触发安装，避免覆盖本机新版本。"""
        return version_tuple(self.version) > version_tuple(current)


class UpdateClient:
    """只访问既有 HTTPS 发布站；连接、校验失败均停止，不切换下载源。"""

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        """网络传输允许离线替身注入，生产地址不接收网页或启动配置覆盖。"""
        self.transport = transport

    def _client(self) -> httpx.Client:
        """使用有限网络等待并拒绝跳转，安装器只能来自固定发布站。"""
        return httpx.Client(
            timeout=httpx.Timeout(60, connect=10), follow_redirects=False,
            transport=self.transport,
        )

    def check(self) -> Release:
        """流式限制清单体积，网络或 JSON 错误只返回可操作的安全提示。"""
        try:
            with self._client() as client, client.stream(
                "GET", RELEASE_BASE_URL + "/latest.json", headers={"Cache-Control": "no-cache"},
            ) as response:
                response.raise_for_status()
                body = bytearray()
                for chunk in response.iter_bytes(chunk_size=4096):
                    body.extend(chunk)
                    if len(body) > _MAX_MANIFEST_BYTES:
                        raise UpdateError("发布清单过大，请检查官方发布站。")
            try:
                payload = json.loads(body.decode("utf-8-sig"))
            except (UnicodeError, ValueError) as exc:
                raise UpdateError("发布清单格式无效，请稍后重新检查。") from exc
            return Release.parse(payload)
        except httpx.HTTPError as exc:
            raise UpdateError("检查更新失败，请检查网络连接与官方发布站后重试。") from exc

    def download(
        self, release: Release, directory: Path, *, cancelled: threading.Event,
        progress: Callable[[int, int | None], None],
    ) -> Path:
        """校验后原子放入缓存；取消、断流或散列错误只删除本次临时文件。"""
        # 即使调用方绕过清单解析，也不能借发布对象改变下载目录或执行文件名。
        release = Release.parse(vars(release))
        temporary: Path | None = None
        try:
            if cancelled.is_set():
                raise UpdateCancelled("已取消更新。")
            directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=directory, suffix=".download", delete=False,
            ) as out:
                temporary = Path(out.name)
                with self._client() as client, client.stream(
                    "GET", RELEASE_BASE_URL + "/" + release.filename,
                    headers={"Accept-Encoding": "identity"},
                ) as response:
                    response.raise_for_status()
                    length = response.headers.get("content-length")
                    if length is not None and not re.fullmatch(r"[0-9]{1,10}", length):
                        raise UpdateError("安装包大小信息无效，已取消下载。")
                    total = int(length) if length is not None else None
                    if total is not None and total > _MAX_INSTALLER_BYTES:
                        raise UpdateError("安装包超过大小限制，已取消下载。")
                    received, digest = 0, hashlib.sha256()
                    for chunk in response.iter_bytes(chunk_size=256 * 1024):
                        if cancelled.is_set():
                            raise UpdateCancelled("已取消更新。")
                        received += len(chunk)
                        if received > _MAX_INSTALLER_BYTES:
                            raise UpdateError("安装包超过大小限制，已取消下载。")
                        out.write(chunk)
                        digest.update(chunk)
                        progress(received, total)
                    if cancelled.is_set():
                        raise UpdateCancelled("已取消更新。")
                    if not received or (total is not None and received != total):
                        raise UpdateError("安装包下载不完整，请重新下载。")
                    if digest.hexdigest() != release.sha256:
                        raise UpdateError("安装包 SHA256 校验失败，已取消升级，请重新下载。")
            installer = directory / release.filename
            temporary.replace(installer)
            return installer
        except httpx.HTTPError as exc:
            raise UpdateError("安装包下载失败，请检查网络连接后重试。") from exc
        except OSError as exc:
            raise UpdateError("安装包无法写入，请检查程序目录权限和可用磁盘空间。") from exc
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as exc:
                    raise UpdateError("下载临时文件清理失败，请检查程序目录权限。") from exc


def can_install(directory: Path) -> bool:
    """只有 Windows 完整桌面包可由安装器原位替换，源码和 wheel 保留各自安装方式。"""
    return (sys.platform == "win32" and bool(getattr(sys, "frozen", False))
            and Path(sys.executable).resolve() == (directory / "taobot.exe").resolve()
            and (directory / "taobot-cli.exe").is_file())


def launch_installer(
    installer: Path, directory: Path, release: Release,
) -> subprocess.Popen[bytes]:
    """交给原生安装器处理占用文件和安装确认，网页不能指定命令或结束其他进程。"""
    if not can_install(directory):
        raise UpdateError("当前为源码或 wheel 运行，请使用原安装方式升级。")
    release = Release.parse(vars(release))
    expected = directory / "data" / "updates" / release.filename
    if installer.resolve() != expected.resolve() or not installer.is_file():
        raise UpdateError("未找到本次校验的安装包，请重新下载。")
    # 启动前重新校验磁盘内容，不能把下载后被替换的缓存直接执行。
    digest = hashlib.sha256()
    try:
        with installer.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise UpdateError("无法读取安装包，请检查文件权限后重新下载。") from exc
    if digest.hexdigest() != release.sha256:
        raise UpdateError("安装包 SHA256 校验失败，未启动安装器。")
    try:
        return subprocess.Popen(
            [str(installer.resolve()), "/NORESTART", "/SP-", f"/DIR={directory.resolve()}"],
            cwd=directory, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True,
            creationflags=subprocess.DETACHED_PROCESS if os.name == "nt" else 0,
        )
    except OSError as exc:
        raise UpdateError("无法启动安装器，请检查系统权限或安全软件拦截。") from exc
