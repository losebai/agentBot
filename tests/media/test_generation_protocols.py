"""直接图片和对话音频的固定协议、参数与结果边界。"""

import base64
import json

import httpx
import pytest

from agent_bot.ai.contracts import ModelMediaCapabilities
from agent_bot.ai.providers.transport import ProviderTransport
from agent_bot.media.errors import MediaError
from agent_bot.models import ChatMediaRequest, ChatMessage
from ai.test_providers import call
from media.test_inputs import picture


def resolved(profile="gpt-image", *, audio=True, protocol="openai-chat"):
    """构造启用能力的模型快照，名称不决定能力。"""
    selected = call(protocol).resolved
    return selected.model_copy(
        update={
            "model": selected.model.model_copy(
                update={
                    "media_initialized": True,
                    "media": ModelMediaCapabilities(
                        image_api_profile=profile, audio_chat_enabled=audio
                    ),
                }
            )
        }
    )


def media_request(kind="IMAGE", format="png"):
    """使用真实统一请求契约，不向上游传入任意服务地址。"""
    fields = (
        {"prompt": "画一只猫", "image_format": format}
        if kind == "IMAGE"
        else {
            "messages": (ChatMessage(role="user", content="你看到了什么？"),),
            "voice": "alloy",
            "audio_format": format,
        }
    )
    return ChatMediaRequest(
        request_id="r",
        session_id="s",
        user="u",
        model="alias",
        output_type=kind,
        timeout_seconds=120,
        max_bytes=1024,
        **fields,
    )


@pytest.mark.parametrize(
    "profile,format",
    [("gpt-image", "png"), ("gpt-image", "jpeg"), ("gpt-image", "webp"), ("legacy-b64", "png")],
)
async def test_image_payload_profiles(profile, format):
    """两种图片接口参数互不混用，响应固定要求内联 Base64。"""
    from agent_bot.media.providers import MediaProvider

    sent = []
    raw = picture({"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}[format])

    def handle(request):
        """模拟供应商生成响应，记录负载供结构断言。"""
        sent.append(json.loads(request.content))
        assert request.url.path.endswith("/images/generations")
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(raw).decode()}]})

    provider = MediaProvider(ProviderTransport(httpx.MockTransport(handle)))
    try:
        result = await provider.generate(media_request(format=format), resolved(profile), None)
        assert base64.b64decode(result.items[0].data) == raw
        assert sent[0]["n"] == 1
        if profile == "gpt-image":
            assert sent[0]["output_format"] == format and "response_format" not in sent[0]
        else:
            assert sent[0]["response_format"] == "b64_json" and "output_format" not in sent[0]
    finally:
        await provider.aclose()


async def test_audio_uses_conversation_and_returns_transcript():
    """音频生成提交整段对话，不能替换成朗读用户问题的 TTS。"""
    from agent_bot.media.providers import MediaProvider

    sent = []

    def handle(request):
        """只接受对话端点，返回文字和可验证的 PCM 数据。"""
        assert request.url.path.endswith("/chat/completions")
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "audio": {"data": "AAE=", "transcript": "回答"},
                        },
                    }
                ]
            },
        )

    provider = MediaProvider(ProviderTransport(httpx.MockTransport(handle)))
    try:
        request = media_request("AUDIO", "pcm")
        result = await provider.generate(request, resolved(), None)
        assert result.text == "回答" and result.items[0].mime_type == "audio/pcm"
        assert sent[0]["modalities"] == ["text", "audio"] and sent[0]["stream"] is False
        assert sent[0]["messages"] == [m.model_dump() for m in request.messages]
    finally:
        await provider.aclose()


async def test_media_request_uses_provider_user_agent():
    """直接媒体调用与文本模型使用同一供应商 User-Agent。"""
    from agent_bot.media.providers import MediaProvider

    raw = picture("PNG")

    def handle(request):
        """检查最终媒体请求头并返回单一内联图片。"""
        assert request.headers["user-agent"] == "AgentBot-Media/1.0"
        return httpx.Response(
            200, json={"data": [{"b64_json": base64.b64encode(raw).decode()}]}
        )

    selected = resolved()
    selected = selected.model_copy(update={
        "provider": selected.provider.model_copy(update={"user_agent": "AgentBot-Media/1.0"})
    })
    provider = MediaProvider(ProviderTransport(httpx.MockTransport(handle)))
    try:
        await provider.generate(media_request(), selected, None)
    finally:
        await provider.aclose()


@pytest.mark.parametrize(
    "value",
    [
        {"data": [{"url": "https://arbitrary.invalid"}]},
        {"data": [{"b64_json": "?"}]},
        {"data": []},
        {"data": [{"b64_json": "AA=="}, {"b64_json": "AA=="}]},
    ],
)
async def test_invalid_generation_never_downloads_urls(value):
    """供应商返回错误格式时只失败，不发第二个请求或自动重试。"""
    from agent_bot.media.providers import MediaProvider

    count = 0

    def handle(request):
        """计数可以证明 URL 不会被跟随下载。"""
        nonlocal count
        count += 1
        return httpx.Response(200, json=value)

    provider = MediaProvider(ProviderTransport(httpx.MockTransport(handle)))
    try:
        with pytest.raises(MediaError):
            await provider.generate(media_request(), resolved(), None)
        assert count == 1
    finally:
        await provider.aclose()


async def test_unsupported_profile_does_not_call_provider():
    """不支持的协议和格式在产生计费副作用前拒绝。"""
    from agent_bot.media.providers import MediaProvider

    def reject(request):
        """预检失败时不能到达 HTTP 层。"""
        pytest.fail("unexpected upstream call")

    provider = MediaProvider(ProviderTransport(httpx.MockTransport(reject)))
    try:
        for request, model in [
            (media_request(format="jpeg"), resolved("legacy-b64")),
            (media_request(), resolved("none")),
            (media_request(), resolved(protocol="ollama")),
            (media_request("AUDIO", "pcm"), resolved(audio=False)),
        ]:
            with pytest.raises(MediaError):
                await provider.generate(request, model, None)
    finally:
        await provider.aclose()


async def test_moss_single_speaker_sends_current_text_and_voice_id():
    """单人语音使用 MOSS 独立端点，保留鉴权且不把历史聊天朗读进去。"""
    from pydantic import SecretStr

    from agent_bot.media.providers import MediaProvider

    sent = []

    def handle(request):
        """检查实际 HTTP 请求，不访问上游付费服务。"""
        sent.append((request.url.path, json.loads(request.content), request.headers))
        return httpx.Response(200, content=b"RIFF" + b"\0" * 4 + b"WAVE" + b"\0" * 12)

    selected = resolved(profile="none", protocol="mossapi")
    request = media_request("AUDIO", "wav").model_copy(update={
        "messages": (
            ChatMessage(role="user", content="上一轮"),
            ChatMessage(role="user", content="请朗读这句"),
        ),
        "voice": "voice-uuid",
    })
    provider = MediaProvider(ProviderTransport(httpx.MockTransport(handle)))
    try:
        result = await provider.generate(request, selected, SecretStr("private-key"))
        assert result.items[0].mime_type == "audio/wav"
        assert base64.b64decode(result.items[0].data).startswith(b"RIFF")
        path, payload, headers = sent[0]
        assert path == "/v1/audio/speech"
        assert payload == {"model": selected.model.upstream_model, "input": "请朗读这句",
                           "voice_id": "voice-uuid", "response_format": "wav",
                           "delivery_method": "audio"}
        assert headers["authorization"] == "Bearer private-key"
    finally:
        await provider.aclose()


async def test_moss_image_downloads_one_public_png_without_forwarding_credential():
    """MOSS 生图显式关闭水印，单张 URL 下载不向图片域名转发密钥。"""
    from agent_bot.media.providers import MediaProvider

    sent = []
    image = picture("PNG")

    def generate(request):
        """记录生成参数。"""
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"url": "https://cdn.example.com/a.png"}]})

    def download(request):
        """下载只有一跳，且不能传入供应商鉴权头。"""
        assert request.url.host == "cdn.example.com"
        assert "authorization" not in request.headers
        sent.append("download")
        return httpx.Response(200, content=image)

    main = ProviderTransport(httpx.MockTransport(generate))
    asset = ProviderTransport(httpx.MockTransport(download))
    provider = MediaProvider(main, image_transport=asset)
    try:
        result = await provider.generate(
            media_request(), resolved("moss-url", protocol="mossapi"), None,
        )
        assert base64.b64decode(result.items[0].data) == image
        assert sent == [{"model": "Qwen/X", "prompt": "画一只猫", "n": 1,
                         "response_format": "url",
                         "output_watermark": {"enabled": False}}, "download"]
    finally:
        await provider.aclose()
        await asset.aclose()


@pytest.mark.parametrize("url", ["http://cdn.example.com/a.png", "https://127.0.0.1/a.png",
                                 "https://localhost/a.png", "https://private@cdn.example.com/a.png"])
async def test_moss_image_rejects_unsafe_url_without_download(url):
    """生成成功后仍验证资产 URL，拒绝内网、非 HTTPS 或带凭据的地址。"""
    from agent_bot.media.providers import MediaProvider

    def generate(request):
        """只返回上游提供的 URL。"""
        return httpx.Response(200, json={"data": [{"url": url}]})

    def reject(request):
        """非法 URL 不应触发任何下载。"""
        pytest.fail("unexpected image download")

    provider = MediaProvider(ProviderTransport(httpx.MockTransport(generate)),
                             image_transport=ProviderTransport(httpx.MockTransport(reject)))
    try:
        with pytest.raises(MediaError, match="MEDIA_INVALID_RESPONSE"):
            await provider.generate(media_request(), resolved("moss-url", protocol="mossapi"), None)
    finally:
        await provider.aclose()
        await provider.image_transport.aclose()


async def test_moss_rejects_incompatible_media_before_network():
    """MOSS 只支持已声明的 PNG 生图和带 voice_id 的单人语音。"""
    from agent_bot.media.providers import MediaProvider

    def reject(request):
        """能力拒绝必须发生在计费请求之前。"""
        pytest.fail("unexpected upstream call")

    provider = MediaProvider(ProviderTransport(httpx.MockTransport(reject)))
    try:
        for request, model, code in [
            (media_request(format="jpeg"), resolved("moss-url", protocol="mossapi"),
             "MEDIA_FORMAT_UNSUPPORTED"),
            (media_request(), resolved("gpt-image", protocol="mossapi"),
             "MEDIA_IMAGE_UNSUPPORTED"),
            (media_request("AUDIO", "mp3"), resolved("none", protocol="mossapi"),
             "MEDIA_VOICE_ID_REQUIRED"),
        ]:
            with pytest.raises(MediaError, match=code):
                await provider.generate(request, model, None)
    finally:
        await provider.aclose()


@pytest.mark.parametrize("protocol", ["openai-chat", "openai-responses"])
async def test_openai_speech_reads_only_requested_text(protocol):
    """朗读模式使用 OpenAI 标准语音端点，不能将历史记录发送给语音接口。"""
    from pydantic import SecretStr

    from agent_bot.media.providers import MediaProvider

    def handle(request):
        """核对协议字段、鉴权和只请求一次的二进制响应。"""
        assert request.url.path == "/v1/audio/speech"
        assert request.headers["authorization"] == "Bearer private-key"
        assert json.loads(request.content) == {
            "model": "Qwen/X", "input": "你好", "voice": "alloy", "response_format": "pcm",
        }
        return httpx.Response(200, content=b"\x00\x01")

    provider = MediaProvider(ProviderTransport(httpx.MockTransport(handle)))
    try:
        request = media_request("AUDIO", "pcm").model_copy(update={
            "audio_mode": "speech",
            "messages": (ChatMessage(role="user", content="上一轮"),
                         ChatMessage(role="user", content="你好")),
        })
        result = await provider.generate(
            request, resolved(protocol=protocol), SecretStr("private-key"),
        )
        assert result.text is None and base64.b64decode(result.items[0].data) == b"\x00\x01"
    finally:
        await provider.aclose()
