"""逐群串行的消息触发自动发言协调器。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent

from agent_bot.group_context import RecentGroupContextStoreProtocol
from agent_bot.integrations.onebot.auto_speak import (
    AgentNameProvider,
    AutoSpeakBot,
    AutoSpeakMetadataProvider,
    AutoSpeakService,
)
from agent_bot.models import ChatContext


class MessageAutoSpeakService(Protocol):
    """逐消息协调器依赖的不可变自动发言运行时。"""

    def accepts_message(self, bot_id: str, group_id: str) -> bool:
        """Return whether the runtime accepts this group message."""

        ...

    async def handle_group_message(
        self,
        bot: AutoSpeakBot,
        group_id: str,
        recent_group_context: str | None,
        *,
        trigger_message: str,
        agent_name: str | None = None,
        chat_context_provider: AutoSpeakMetadataProvider | None = None,
        no_reply_recorder: Callable[[str], Awaitable[None]] | None = None,
    ) -> bool:
        """把捕获的当前消息与近期群背景交给自动发言运行时。"""

        ...


ServiceProvider = Callable[[], MessageAutoSpeakService | AutoSpeakService | None]
ContextStoreProvider = Callable[[], RecentGroupContextStoreProtocol]
RecentTextRecorder = Callable[[Bot, GroupMessageEvent], Awaitable[None]]
ChatContextProvider = Callable[[Bot, GroupMessageEvent], Awaitable[ChatContext]]


class GroupAutoSpeakTrigger:
    """按 Bot 与群串行完成记录、上下文快照和一次自由发言判断。"""

    def __init__(
        self,
        *,
        service_provider: ServiceProvider,
        recent_context_store_provider: ContextStoreProvider,
        record_recent_group_text: RecentTextRecorder,
        agent_name_provider: AgentNameProvider,
        chat_context_provider: ChatContextProvider | None = None,
        no_reply_recorder: Callable[[Bot, GroupMessageEvent, str], Awaitable[None]] | None = None,
    ) -> None:
        """保存动态运行时入口和现有近期上下文边界。"""

        self._service_provider = service_provider
        self._recent_context_store_provider = recent_context_store_provider
        self._record_recent_group_text = record_recent_group_text
        self._agent_name_provider = agent_name_provider
        self._chat_context_provider = chat_context_provider
        self._no_reply_recorder = no_reply_recorder
        self._group_locks: dict[tuple[str, str], asyncio.Lock] = {}

    async def handle(self, bot: Bot, event: GroupMessageEvent) -> None:
        """非目标只记录群消息；目标在群锁内保存快照再判断，禁止冒充机器人发送。"""

        bot_id = str(bot.self_id)
        group_id = str(event.group_id)
        if str(event.user_id) == bot_id:
            return
        service = self._service_provider()
        if service is None or not service.accepts_message(bot_id, group_id):
            await self._record_recent_group_text(bot, event)
            return

        lock = self._group_locks.setdefault((bot_id, group_id), asyncio.Lock())
        async with lock:
            await self._record_recent_group_text(bot, event)
            agent_name = await self._agent_name_provider(bot_id, group_id)
            context = await asyncio.to_thread(
                self._recent_context_store_provider().context,
                bot_id=bot_id,
                group_id=group_id,
                agent_name=agent_name,
            )
            # 原事件正文与本轮快照一起固化；不能用渲染文本末行猜测当前消息。
            await service.handle_group_message(
                bot, group_id, context,
                trigger_message=event.original_message.extract_plain_text(),
                agent_name=agent_name,
                chat_context_provider=(
                    (lambda: self._chat_context_provider(bot, event))
                    if self._chat_context_provider is not None else None
                ),
                **({"no_reply_recorder": lambda reason: self._no_reply_recorder(bot, event, reason)}
                   if self._no_reply_recorder is not None else {}),
            )
