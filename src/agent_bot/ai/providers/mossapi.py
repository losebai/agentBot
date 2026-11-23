"""MOSS API 的模型目录传输适配。

MOSS 的本次接入面向单人语音和文生图，普通文本对话端点不在媒体供应商职责内；
保留独立客户端是为了让管理端显式发现模型；媒体生成拥有自己的连接池。
"""

from collections.abc import AsyncIterator

from agent_bot.ai.contracts import ProviderCall, ProviderDelta, ProviderResult
from agent_bot.ai.errors import AiError
from agent_bot.ai.providers.transport import ProviderTransport
from agent_bot.models import LlmRequestOptions


class MossApiProvider:
    """仅提供 MOSS 模型发现所需的传输，误用于文本请求时明确失败。"""

    def __init__(self, transport=None, *, provider_transport: ProviderTransport | None = None):
        """允许测试注入 HTTP 传输，生命周期由核心运行时统一关闭。"""
        self.transport = provider_transport or ProviderTransport(transport)

    def validate_options(self, options: LlmRequestOptions) -> None:
        """MOSS 媒体模型没有普通文本推理能力，禁止静默改用其他协议。"""
        raise AiError("AI_PROTOCOL_UNSUPPORTED", status_code=422)

    async def complete(self, call: ProviderCall) -> ProviderResult:
        """普通文本调用不属于 MOSS API 媒体供应商的支持范围。"""
        raise AiError("AI_PROTOCOL_UNSUPPORTED", status_code=422)

    def stream(self, call: ProviderCall) -> AsyncIterator[ProviderDelta]:
        """流式文本请求也明确拒绝，不尝试以语音接口替代。"""
        raise AiError("AI_PROTOCOL_UNSUPPORTED", status_code=422)

    async def aclose(self) -> None:
        """释放 MOSS 供应商专用连接池。"""
        await self.transport.aclose()
