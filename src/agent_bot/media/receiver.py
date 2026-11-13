"""OneBot 视频接收与媒体资产登记，限制下载来源、大小和 MP4 容器。"""

from __future__ import annotations

import asyncio
from urllib.parse import urljoin

import httpx

from agent_bot.agent.tools.public_http import PublicTransport
from agent_bot.media.contracts import MediaAssetView, MediaOwner
from agent_bot.media.errors import MediaError
from agent_bot.media.video import MAX_VIDEO_BYTES
from agent_bot.multimodal import (
    MAX_REPORTED_VIDEO_BYTES,
    InvalidVideoAttachmentError,
    validate_qq_video_url,
)


class QQVideoDownloader:
    """通过固定公网传输下载 QQ 视频，重定向每跳重新校验域名。"""

    def __init__(self, *, transport=None, timeout_seconds: float = 30.0):
        """测试可注入传输层，生产环境不使用代理或自动重试。"""
        self.transport = transport
        self.timeout_seconds = timeout_seconds

    async def fetch(self, url: str) -> bytes:
        """流式读取不超过 100 MiB 的视频，超时和网络错误统一返回媒体错误。"""
        try:
            return await asyncio.wait_for(self._fetch(url), self.timeout_seconds)
        except InvalidVideoAttachmentError as error:
            raise MediaError("BILIBILI_INVALID_MEDIA", status_code=422) from error
        except (httpx.HTTPError, ValueError, TimeoutError) as error:
            raise MediaError("MEDIA_VIDEO_DOWNLOAD_FAILED") from error

    async def _fetch(self, url: str) -> bytes:
        """拒绝非 QQ/Tencent HTTPS 地址及超过上限的响应。"""
        current = validate_qq_video_url(url)
        async with httpx.AsyncClient(
            transport=self.transport or PublicTransport(),
            trust_env=False,
            follow_redirects=False,
            timeout=self.timeout_seconds,
        ) as client:
            for redirect in range(3):
                async with client.stream(
                    "GET", current, headers={"Accept-Encoding": "identity"}
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location or redirect == 2:
                            raise MediaError("MEDIA_VIDEO_DOWNLOAD_FAILED")
                        current = validate_qq_video_url(urljoin(current, location))
                        continue
                    if not 200 <= response.status_code < 300:
                        raise MediaError("MEDIA_VIDEO_DOWNLOAD_FAILED")
                    content_length = response.headers.get("content-length")
                    if content_length is not None:
                        try:
                            reported = int(content_length)
                        except ValueError as error:
                            raise MediaError("MEDIA_VIDEO_DOWNLOAD_FAILED") from error
                        if not 0 < reported <= MAX_VIDEO_BYTES:
                            raise MediaError("MEDIA_TOO_LARGE", status_code=413)
                    content = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        if len(content) + len(chunk) > MAX_VIDEO_BYTES:
                            raise MediaError("MEDIA_TOO_LARGE", status_code=413)
                        content.extend(chunk)
                    if not content:
                        raise MediaError("BILIBILI_INVALID_MEDIA", status_code=422)
                    return bytes(content)
        raise MediaError("MEDIA_VIDEO_DOWNLOAD_FAILED")


class VideoAssetReceiver:
    """将可信 QQ 视频下载为当前会话的投稿输入资产。"""

    def __init__(self, store, *, downloader: QQVideoDownloader | None = None):
        """媒体存储由宿主注入，资产归属始终来自消息外层会话。"""
        self.store = store
        self.downloader = downloader or QQVideoDownloader()

    async def register(
        self, bot, owner: MediaOwner, segment, *, group_id: int | None,
    ) -> MediaAssetView:
        """解析 OneBot 视频地址并保存 MP4；模型不能指定文件路径或 owner。"""
        if segment.type != "video":
            raise ValueError("unsupported video segment")
        data = segment.data
        reported_size = data.get("file_size", data.get("size"))
        if reported_size is not None:
            try:
                valid_size = 0 < int(reported_size) <= MAX_REPORTED_VIDEO_BYTES
            except (TypeError, ValueError):
                valid_size = False
            if not valid_size:
                raise MediaError("MEDIA_TOO_LARGE", status_code=413)
        url = data.get("url") or data.get("file")
        if not isinstance(url, str) or not url:
            file_id = data.get("file_id") or data.get("id")
            if not isinstance(file_id, str) or not file_id:
                raise MediaError("MEDIA_VIDEO_URL_REQUIRED", status_code=422)
            if group_id is None:
                response = await bot.call_api("get_private_file_url", file_id=file_id)
            else:
                params = {"group_id": group_id, "file_id": file_id}
                if data.get("busid") is not None:
                    params["busid"] = int(data["busid"])
                response = await bot.call_api("get_group_file_url", **params)
            url = response.get("url") if isinstance(response, dict) else None
        if not isinstance(url, str) or not url:
            raise MediaError("MEDIA_VIDEO_DOWNLOAD_FAILED")
        content = await self.downloader.fetch(url)
        return await self.store.put(
            owner=owner,
            purpose="input",
            data=content,
            mime_type="video/mp4",
        )
