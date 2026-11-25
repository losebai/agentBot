"""主动问候调度与运行配置校验测试。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import SecretStr, ValidationError

from agent_bot.config import PluginConfig
from agent_bot.integrations.onebot.greeting import GreetingBot, GreetingService
from agent_bot.services.conversation_queue import ConversationJob


def make_config(**overrides: object) -> SimpleNamespace:
    """构造只包含问候字段的轻量运行配置。"""
    values: dict[str, object] = {
        "chat_greeting_frequency": "low",
        "chat_greeting_time_range": "",
        "chat_greeting_bot_id": SecretStr("90001"),
        "chat_greeting_owner_id": "10001",
        "chat_greeting_prompt": "请用轻松语气问候主人。",
        "chat_greeting_groups": set(),
        "chat_group_shared_session": False,
        "chat_active_actions_paused": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class Clock:
    """允许测试把调度时间精确推进到到期点。"""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now


def build_service(
    config: SimpleNamespace,
    *,
    clock: Clock,
    jobs: list[ConversationJob],
    bot_provider: Callable[[str], GreetingBot | None] | None = None,
    submitter: Callable[[ConversationJob], Awaitable[str]] | None = None,
) -> GreetingService:
    """连接内存配置、机器人和队列，避免启动真实 OneBot。"""
    if bot_provider is None:
        def bot_provider(bot_id: str) -> GreetingBot:
            """按配置中的 QQ 号返回相应的在线机器人。"""
            return SimpleNamespace(self_id=bot_id)
    if submitter is None:
        async def submitter(job: ConversationJob) -> str:
            """记录成功入队的任务，返回队列回执。"""
            jobs.append(job)
            return "queued"

    return GreetingService(
        config_provider=lambda: config,
        bot_provider=bot_provider,
        job_submitter=submitter,
        session_secret_provider=lambda: "session-secret",
        clock=clock,
    )


@pytest.mark.parametrize(
    ("frequency", "interval"),
    [
        ("low", timedelta(hours=1)),
        ("medium", timedelta(minutes=30)),
        ("high", timedelta(minutes=10)),
    ],
)
async def test_frequency_schedules_one_job_after_configured_interval(
    frequency: str, interval: timedelta,
) -> None:
    """首次运行只建立计时，到期后才把问候交给普通队列。"""
    config = make_config(chat_greeting_frequency=frequency)
    clock = Clock()
    jobs: list[ConversationJob] = []
    service = build_service(config, clock=clock, jobs=jobs)

    assert await service.run_once() is False
    assert jobs == []
    clock.now += interval - timedelta(seconds=1)
    assert await service.run_once() is False
    clock.now += timedelta(seconds=1)
    assert await service.run_once() is True
    assert len(jobs) == 1
    clock.now += interval
    assert await service.run_once() is True
    assert len(jobs) == 2


async def test_off_frequency_never_enqueues() -> None:
    """关闭问候时不创建任何私聊任务。"""
    config = make_config(chat_greeting_frequency="off")
    clock = Clock()
    jobs: list[ConversationJob] = []
    service = build_service(config, clock=clock, jobs=jobs)

    for _ in range(2):
        clock.now += timedelta(days=7)
        assert await service.run_once() is False
    assert jobs == []


async def test_offline_bot_does_not_consume_due_attempt() -> None:
    """机器人离线时保留到期状态，恢复在线后仍会发送本轮问候。"""
    config = make_config()
    clock = Clock()
    jobs: list[ConversationJob] = []
    online = False
    bot = SimpleNamespace(self_id="90001")
    service = build_service(
        config,
        clock=clock,
        jobs=jobs,
        bot_provider=lambda _bot_id: bot if online else None,
    )

    await service.run_once()
    clock.now += timedelta(hours=1)
    assert await service.run_once() is False
    online = True
    assert await service.run_once() is True
    assert len(jobs) == 1


async def test_global_pause_preserves_due_attempt() -> None:
    """全局暂停期间不入队，取消暂停后仍可发送已到期的问候。"""
    config = make_config()
    clock = Clock()
    jobs: list[ConversationJob] = []
    service = build_service(config, clock=clock, jobs=jobs)

    await service.run_once()
    clock.now += timedelta(hours=1)
    config.chat_active_actions_paused = True
    assert await service.run_once() is False
    config.chat_active_actions_paused = False
    assert await service.run_once() is True
    assert len(jobs) == 1


async def test_enqueue_failure_keeps_due_attempt_for_retry() -> None:
    """入队失败不推进下一次时间，避免丢失一次主动问候。"""
    config = make_config()
    clock = Clock()
    jobs: list[ConversationJob] = []
    failures = [RuntimeError("queue unavailable")]

    async def submitter(job: ConversationJob) -> str:
        """首轮模拟持久队列故障，下一轮提供入队回执。"""
        if failures:
            raise failures.pop()
        jobs.append(job)
        return "queued"

    service = build_service(
        config, clock=clock, jobs=jobs, submitter=submitter,
    )
    await service.run_once()
    clock.now += timedelta(hours=1)
    assert await service.run_once() is False
    assert await service.run_once() is True
    assert len(jobs) == 1


async def test_config_change_restarts_countdown() -> None:
    """频率、发送机器人或主人变化时从变更时刻重新计时。"""
    config = make_config()
    clock = Clock()
    jobs: list[ConversationJob] = []
    service = build_service(config, clock=clock, jobs=jobs)

    await service.run_once()
    clock.now += timedelta(hours=4)
    config.chat_greeting_frequency = "high"
    config.chat_greeting_bot_id = SecretStr("90002")
    config.chat_greeting_owner_id = "10002"
    assert await service.run_once() is False
    clock.now += timedelta(minutes=10)
    assert await service.run_once() is True
    assert jobs[0].bot_id == "90002"
    assert jobs[0].user_id == "10002"
    assert jobs[0].chat_context.sender_id == "10002"


async def test_job_is_private_tool_free_and_bounded() -> None:
    """问候任务固定发送给主人，禁止工具并限制回复长度。"""
    config = make_config()
    clock = Clock()
    jobs: list[ConversationJob] = []
    service = build_service(config, clock=clock, jobs=jobs)
    await service.run_once()
    clock.now += timedelta(hours=1)
    assert await service.run_once() is True

    job = jobs[0]
    assert job.scene == "private"
    assert job.bot_id == "90001"
    assert job.user_id == "10001"
    assert job.chat_tools == ()
    assert job.auto_speak_max_reply_chars == 300
    assert job.chat_context.scene == "private"
    assert job.prompt == "请用轻松语气问候主人。"


async def test_multiple_groups_and_private_target_keep_separate_due_times() -> None:
    """同轮按目标入队，群失败只保留该群到期状态，不重复成功目标。"""
    config = make_config(chat_greeting_groups={"20001", "20002"})
    clock = Clock()
    jobs: list[ConversationJob] = []
    failed = True

    async def submitter(job: ConversationJob) -> str:
        """模拟一个群首次入队失败，验证其他群和私聊不受牵连。"""
        nonlocal failed
        if job.group_id == "20002" and failed:
            failed = False
            raise RuntimeError("queue unavailable")
        jobs.append(job)
        return "queued"

    service = build_service(config, clock=clock, jobs=jobs, submitter=submitter)
    assert await service.run_once() is False
    clock.now += timedelta(hours=1)
    assert await service.run_once() is True
    assert [(job.scene, job.group_id) for job in jobs] == [
        ("private", None), ("group", "20001"),
    ]
    assert await service.run_once() is True
    assert [job.group_id for job in jobs] == [None, "20001", "20002"]
    for job in jobs[1:]:
        assert job.user_id == "90001"
        assert job.chat_context.scene == "group"
        assert job.chat_context.group_id == job.group_id
        assert job.chat_context.sender_id == "90001"
        assert job.chat_tools == ()
        assert job.session_id != jobs[0].session_id
    assert jobs[1].session_id != jobs[2].session_id
    assert await service.run_once() is False


async def test_group_only_targets_and_config_change_restart_countdown() -> None:
    """无主人 QQ 也可发群；更改目标群后重计时并移除旧群。"""
    config = make_config(chat_greeting_owner_id=None, chat_greeting_groups={"20001"})
    clock = Clock()
    jobs: list[ConversationJob] = []
    service = build_service(config, clock=clock, jobs=jobs)
    assert await service.run_once() is False
    clock.now += timedelta(minutes=30)
    config.chat_greeting_groups = {"20002"}
    assert await service.run_once() is False
    clock.now += timedelta(minutes=30)
    assert await service.run_once() is False
    clock.now += timedelta(minutes=30)
    assert await service.run_once() is True
    assert [job.group_id for job in jobs] == ["20002"]


def make_plugin_config(**overrides: object) -> PluginConfig:
    """构造最小完整插件配置，供问候字段验证复用。"""
    return PluginConfig(
        onebot_v11_access_token="test-onebot-access-token-with-enough-entropy",
        chat_session_secret="test-session-secret-with-enough-entropy",
        **overrides,
    )


def test_greeting_defaults_to_off_and_requires_bot_and_target() -> None:
    """默认关闭；启用时要求发送机器人和至少一个私聊或群聊目标。"""
    assert make_plugin_config().chat_greeting_frequency == "off"
    with pytest.raises(ValidationError, match="greeting requires bot and target"):
        make_plugin_config(chat_greeting_frequency="low")
    assert make_plugin_config(
        chat_greeting_frequency="high", chat_greeting_bot_id="90001",
        chat_greeting_groups=["20001", "20002"],
    ).chat_greeting_groups == {"20001", "20002"}


@pytest.mark.parametrize("groups", [["01234"], ["abc"], list(map(str, range(10000, 10021)))])
def test_greeting_rejects_invalid_group_targets(groups: list[str]) -> None:
    """禁止非法群号和超过 20 个的群目标。"""
    with pytest.raises(ValidationError):
        make_plugin_config(chat_greeting_groups=groups)


@pytest.mark.parametrize("field", ["chat_greeting_bot_id", "chat_greeting_owner_id"])
def test_greeting_rejects_invalid_qq_ids(field: str) -> None:
    """发送机器人和主人 QQ 均使用统一的 QQ 号格式。"""
    values: dict[str, object] = {
        "chat_greeting_frequency": "low",
        "chat_greeting_bot_id": "90001",
        "chat_greeting_owner_id": "10001",
        field: "01234",
    }
    with pytest.raises(ValidationError):
        make_plugin_config(**values)


async def test_greeting_time_range_preserves_due_and_hot_updates():
    """问候时段独立于自动回复，关闭窗口不推进到期时间，热修改后只发送一轮。"""
    config = make_config(chat_greeting_time_range="22:00-06:00",
                         chat_auto_speak_time_range="09:00-18:00")
    clock = Clock()
    jobs = []
    service = build_service(config, clock=clock, jobs=jobs)
    assert not await service.run_once()
    clock.now += timedelta(hours=1)  # 北京时间 09:00，自动回复允许但问候禁止。
    assert not await service.run_once()
    assert jobs == []
    config.chat_greeting_time_range = "09:00-18:00"
    assert await service.run_once()
    assert len(jobs) == 1
    assert not await service.run_once()
    clock.now += timedelta(hours=9)  # 北京时间 18:00，不包含结束点。
    assert not await service.run_once()
    assert len(jobs) == 1
