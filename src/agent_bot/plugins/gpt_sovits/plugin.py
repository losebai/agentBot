"""GPT-SoVITS 语音插件，只持有语音客户端及其配置代际。"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from agent_bot.integrations.gpt_sovits import GptSoVitsClient
from agent_bot.media.store import finish_cleanup
from agent_bot.plugins.catalog import GPT_SOVITS_METADATA
from agent_bot.plugins.contracts import PluginContext

if TYPE_CHECKING:
    from agent_bot.config import RuntimeConfig
    from agent_bot.core.application import ApplicationRuntime


class GptSoVitsResources:
    """一代 GPT-SoVITS 客户端，配置切换后由宿主排空并归还。"""

    def __init__(self, config: RuntimeConfig) -> None:
        """只有插件已启用时才按配置创建客户端；未完成配置保持不可用。"""
        self.client = self._build_client(config)
        self._close_task: asyncio.Task[None] | None = None

    @staticmethod
    def _build_client(config: RuntimeConfig) -> GptSoVitsClient | None:
        """语音开关和固定音色参数齐备后才分配外部 HTTP 客户端。"""
        if not (
            config.chat_tts_enabled
            and config.chat_tts_url is not None
            and config.chat_tts_reference_audio_path is not None
            and config.chat_tts_reference_text is not None
        ):
            return None
        return GptSoVitsClient(
            url=config.chat_tts_url,
            reference_audio_path=config.chat_tts_reference_audio_path,
            reference_text=config.chat_tts_reference_text,
            reference_language=config.chat_tts_reference_language,
            text_language=config.chat_tts_text_language,
            output_directory=config.chat_tts_output_directory,
            speed_factor=config.chat_tts_speed,
            timeout_seconds=config.chat_tts_timeout_seconds,
            max_input_chars=config.chat_tts_max_input_chars,
            max_audio_bytes=config.chat_tts_max_audio_bytes,
            max_concurrent_requests=config.chat_queue_media_workers,
        )

    async def aclose(self) -> None:
        """只关闭一次；调用者取消时仍等待 HTTP 连接释放完成。"""
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        cancellation: asyncio.CancelledError | None = None
        while not self._close_task.done():
            try:
                await asyncio.shield(self._close_task)
            except asyncio.CancelledError as error:
                cancellation = error
        self._close_task.result()
        if cancellation is not None:
            raise cancellation

    async def _close(self) -> None:
        """只释放本代 HTTP 客户端，不触碰宿主数据库、媒体目录或其他客户端。"""
        if self.client is not None:
            await self.client.aclose()


class GptSoVitsPlugin:
    """GPT-SoVITS 插件的生命周期与公共 Agent 核心解耦。"""

    metadata = GPT_SOVITS_METADATA

    def __init__(self) -> None:
        """构造不读数据库、不创建目录，也不连接 GPT-SoVITS。"""
        self._runtime: ApplicationRuntime | None = None
        self._resources: set[GptSoVitsResources] = set()
        self._running = False

    def prepare(self, context: PluginContext) -> None:
        """登记资源工厂；公共核心构建时通过插件借用当前配置代际。"""
        self._runtime = context.runtime
        context.runtime.gpt_sovits_plugin = self

    def build_resources(self, config: RuntimeConfig) -> GptSoVitsResources:
        """为一次公共快照创建独立客户端，失败前不会改变已发布代际。"""
        if self._runtime is None:
            raise RuntimeError("GPT-SoVITS plugin not prepared")
        resources = GptSoVitsResources(config)
        self._resources.add(resources)
        return resources

    async def release(self, resources: GptSoVitsResources) -> None:
        """归还快照资源并从插件所有权集合移除。"""
        try:
            await resources.aclose()
        finally:
            self._resources.discard(resources)

    async def start(self) -> None:
        """插件启动只发布本地能力，不探测远端服务或提前生成语音。"""
        if self._runtime is None:
            raise RuntimeError("GPT-SoVITS plugin not prepared")
        self._running = True

    async def stop(self) -> None:
        """撤销语音能力后排空请求，再回收所有配置代际。"""
        self._running = False
        if self._runtime is None:
            return

        async def drain() -> None:
            """关闭期间阻止新请求借用即将释放的语音客户端。"""
            from agent_bot.core.application import close_actions

            await self._runtime.gate.begin_refresh()
            await self._runtime.gate.wait_until_idle()
            await close_actions(
                [
                    lambda resources=resources: self.release(resources)
                    for resources in tuple(self._resources)
                ]
            )
            # 宿主随后关闭公共核心；在此之前保持门闩关闭，避免借用已回收的客户端。

        await finish_cleanup(drain())

    async def is_ready(self) -> bool:
        """本地插件已启动即就绪，不因上游 GPT-SoVITS 暂时离线而阻塞宿主。"""
        return self._running

    def bots(self) -> list:
        """语音插件不创建或持有消息平台连接。"""
        return []
