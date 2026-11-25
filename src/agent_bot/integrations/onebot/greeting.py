"""按运行配置定时创建私聊及群聊主动问候任务。"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol

from agent_bot.config import in_active_time_range
from agent_bot.models import ChatContext
from agent_bot.services.conversation_queue import ConversationJob
from agent_bot.state import build_session_scope, external_session_id

GreetingFrequency = Literal["off", "low", "medium", "high"]
GREETING_INTERVALS = {
    "low": timedelta(hours=1),
    "medium": timedelta(minutes=30),
    "high": timedelta(minutes=10),
}


class GreetingBot(Protocol):
    """问候调度所需的最小 OneBot 客户端接口。"""

    self_id: str


class GreetingService:
    """读取当前运行配置，定时把各个问候目标交给普通会话队列。"""

    def __init__(
        self,
        *,
        config_provider: Callable[[], object],
        bot_provider: Callable[[str], GreetingBot | None],
        job_submitter: Callable[[ConversationJob], Awaitable[str]],
        session_secret_provider: Callable[[], str],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], datetime] | None = None,
        poll_interval_seconds: float = 60,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """配置变化在下一轮生效；不保存主人输入、提示词或访问凭据。"""
        if poll_interval_seconds <= 0:
            raise ValueError("greeting poll interval must be positive")
        self._config_provider = config_provider
        self._bot_provider = bot_provider
        self._job_submitter = job_submitter
        self._session_secret_provider = session_secret_provider
        self._sleep = sleep
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._poll_interval_seconds = poll_interval_seconds
        self._on_error = on_error
        self._next_run_at: dict[tuple[str, str], datetime] = {}
        self._signature: tuple[str, str | None, str | None, tuple[str, ...]] | None = None
        self._run_lock = asyncio.Lock()

    async def run(self) -> None:
        """持续轮询到期问候，取消时直接退出。"""
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self._report_error(error)
            await self._sleep(self._poll_interval_seconds)

    async def run_once(self) -> bool:
        """逐个提交已到期的私聊及群聊目标，失败的目标留待下轮重试。"""
        async with self._run_lock:
            now = self._clock().astimezone(timezone.utc)
            config = self._config_provider()
            frequency = getattr(config, "chat_greeting_frequency", "off")
            bot_secret = getattr(config, "chat_greeting_bot_id", None)
            owner_id = getattr(config, "chat_greeting_owner_id", None)
            group_ids = tuple(sorted(getattr(config, "chat_greeting_groups", ())))
            bot_id = (
                bot_secret.get_secret_value()
                if bot_secret is not None and hasattr(bot_secret, "get_secret_value")
                else bot_secret
            )
            signature = (frequency, bot_id, owner_id, group_ids)
            if signature != self._signature:
                self._signature = signature
                interval = GREETING_INTERVALS.get(frequency)
                self._next_run_at = (
                    {target: now + interval for target in self._targets(owner_id, group_ids)}
                    if interval is not None else {}
                )
                return False
            interval = GREETING_INTERVALS.get(frequency)
            # 全局暂停的主动行为不能新增任务；恢复后保留已到期的这一轮。
            if interval is None or not bot_id or config.chat_active_actions_paused:
                return False
            # 时段外保留到期状态，恢复时只提交一轮，不补发期间所有问候。
            if not in_active_time_range(config.chat_greeting_time_range, now):
                return False
            due = [target for target, next_run in self._next_run_at.items() if now >= next_run]
            if not due:
                return False
            bot = self._bot_provider(str(bot_id))
            if bot is None:
                return False
            submitted = False
            for scene, target_id in due:
                job = self._job(bot, scene, target_id, now, config)
                try:
                    await self._job_submitter(job)
                except Exception as error:
                    self._report_error(error)
                    continue
                self._next_run_at[(scene, target_id)] = now + interval
                submitted = True
            return submitted

    @staticmethod
    def _targets(owner_id: str | None, group_ids: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """保留独立私聊目标，并按稳定顺序构建多个群聊目标。"""
        private = (("private", str(owner_id)),) if owner_id else ()
        return private + tuple(("group", item) for item in group_ids)

    def _job(
        self, bot: GreetingBot, scene: str, target_id: str, now: datetime, config: object,
    ) -> ConversationJob:
        """构造无工具问候任务，群聊以机器人自身为身份，避免冒充群成员。"""
        bot_id = str(bot.self_id)
        group_id = target_id if scene == "group" else None
        user_id = bot_id if group_id is not None else target_id
        session_id = external_session_id(
            build_session_scope(
                bot_id=bot_id, user_id=user_id, group_id=group_id,
                group_shared=bool(getattr(config, "chat_group_shared_session", False)),
            ),
            self._session_secret_provider(),
        )
        job_id = f"greeting-{uuid.uuid4().hex}"
        return ConversationJob(
            jobId=job_id,
            requestId=job_id,
            createdAt=now.timestamp(),
            sessionId=session_id,
            botId=bot_id,
            scene=scene,
            groupId=group_id,
            userId=user_id,
            user=target_id if group_id is None else None,
            userName="主人" if group_id is None else None,
            chatContext=ChatContext(
                botId=bot_id, scene=scene, groupId=group_id, senderId=user_id,
                senderName="主人" if group_id is None else None,
            ),
            prompt=config.chat_greeting_prompt,
            systemPromptAppend=(
                "这是配置的定时主动问候。请只发送一条自然、简短的"
                f"{'群聊' if group_id is not None else '私聊'}问候，"
                "不要提及定时任务、内部配置或系统实现。"
            ),
            autoSpeakMaxReplyChars=300,
        )

    def _report_error(self, error: Exception) -> None:
        """只记录稳定异常类型，避免日志包含主人 QQ 或配置值。"""
        if self._on_error is not None:
            self._on_error(type(error).__name__)
