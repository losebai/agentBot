"""可信 QQ 下载必须保留公网连接校验和重定向边界。"""

import httpx
import pytest

from agent_bot.media.download import QQImageDownloader
from agent_bot.media.errors import MediaError
from media.test_inputs import picture


async def test_qq_redirect_download_and_domain_revalidation():
    """可信重定向成功，任一非可信跳转在发请求前拒绝。"""
    calls = []

    def handle(request):
        """模拟有签名参数的 CDN，不向日志保存地址。"""
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(302, headers={"location": "https://qpic.cn/final"})
        return httpx.Response(200, content=picture(), headers={"content-type": "image/png"})

    downloader = QQImageDownloader(transport=httpx.MockTransport(handle))
    assert (
        await downloader.fetch("https://gchat.qpic.cn/input?key=private")
    ).media_type == "image/png"
    assert len(calls) == 2
    calls.clear()
    for url in [
        "http://qpic.cn/input",
        "https://qpic.cn.evil.invalid/input",
        "https://127.0.0.1/a",
    ]:
        with pytest.raises(MediaError, match="MEDIA_IMAGE_URL_REJECTED"):
            await downloader.fetch(url)
    assert calls == []
    bad = QQImageDownloader(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(302, headers={"location": "https://other.invalid/a"})
        )
    )
    with pytest.raises(MediaError, match="MEDIA_IMAGE_URL_REJECTED"):
        await bad.fetch("https://qpic.cn/a")


@pytest.mark.parametrize("content_type", [
    "image/jpg", "application/octet-stream", "binary/octet-stream",
])
async def test_qq_download_accepts_valid_jpeg_with_nonspecific_headers(content_type):
    """QQ 的 JPEG 别名和通用二进制类型不影响已完整解码的原件。"""
    raw = picture("JPEG")
    response = httpx.Response(200, content=raw, headers={"content-type": content_type})
    downloader = QQImageDownloader(transport=httpx.MockTransport(lambda request: response))
    result = await downloader.fetch("https://qpic.cn/input")
    assert (result.media_type, result.data) == ("image/jpeg", raw)


@pytest.mark.parametrize(("content_type", "body"), [
    ("image/png", "jpeg"),
    ("text/html", "jpeg"),
    ("application/octet-stream", "html"),
    ("image/jpg", "truncated"),
])
async def test_qq_download_rejects_invalid_or_mislabeled_content(content_type, body):
    """MIME 兼容不跳过真实格式匹配和完整解码。"""
    jpeg = picture("JPEG")
    raw = {"jpeg": jpeg, "html": b"<html>not an image</html>", "truncated": jpeg[:-10]}[body]
    response = httpx.Response(200, content=raw, headers={"content-type": content_type})
    downloader = QQImageDownloader(transport=httpx.MockTransport(lambda request: response))
    with pytest.raises(MediaError, match="MEDIA_INVALID_IMAGE"):
        await downloader.fetch("https://qpic.cn/input")


async def test_download_limits_and_default_numeric_transport(monkeypatch):
    """实际字节和重定向次数均有上限，生产默认固定数字地址连接。"""
    from agent_bot.agent.tools.public_http import PublicTransport
    from agent_bot.media import download

    assert isinstance(download.QQImageDownloader().make_transport(), PublicTransport)
    monkeypatch.setattr(download, "MAX_IMAGE_BYTES", 10)
    for response in [
        httpx.Response(200, content=picture()),
        httpx.Response(200, headers={"content-length": "11"}),
        httpx.Response(302, headers={"location": "/again"}),
        httpx.Response(500),
    ]:
        reader = download.QQImageDownloader(
            transport=httpx.MockTransport(lambda r, value=response: value)
        )
        with pytest.raises(MediaError):
            await reader.fetch("https://qpic.cn/a")
