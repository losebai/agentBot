"""通过业务库适配器验证缓冲储存的时限、事务及作用域边界。"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pymysql import IntegrityError

from agent_bot.memory.buffer import MemoryBufferStore
from agent_bot.settings import DatabaseParams

ROOT = Path(__file__).resolve().parents[2]
SCOPE = "a" * 64
OTHER_SCOPE = "b" * 64
START = datetime(2026, 11, 24, 1, tzinfo=timezone.utc)


def at(minute: int) -> datetime:
    """使用固定时间验证到期瞬间，无需等待真实时钟。"""
    return START + timedelta(minutes=minute)


@pytest.fixture
def buffer_store(tmp_path: Path) -> MemoryBufferStore:
    """用当前完整初始化建立独立业务库，并启用真正的外键和唯一约束。"""
    path = tmp_path / "memory-buffer.db"
    with sqlite3.connect(path) as connection:
        connection.executescript((ROOT / "sql/agent_bot_init.sqlite.sql").read_text("utf-8"))
    return MemoryBufferStore(
        DatabaseParams(backend="sqlite", sqlite_path=str(path)),
        idle_ttl=timedelta(minutes=10), max_age=timedelta(minutes=25),
    )


@pytest.mark.asyncio
async def test_only_new_scoped_source_extends_live_topic(buffer_store: MemoryBufferStore) -> None:
    """新来源按事件时间续期，失败写入、读取和过期话题都不能续期。"""
    topic = await buffer_store.create_topic(SCOPE, "排班", now=START)
    first = await buffer_store.append_message(
        SCOPE, topic, "event-1", "我周五值班", observed_at=at(7), now=at(8),
    )
    with pytest.raises(LookupError):
        await buffer_store.append_message(
            OTHER_SCOPE, topic, "event-2", "跨范围", observed_at=at(8), now=at(8),
        )
    with pytest.raises(LookupError):
        await buffer_store.append_message(
            SCOPE, first.message_id, "event-2", "消息不是话题", observed_at=at(8), now=at(8),
        )
    with pytest.raises(IntegrityError):
        await buffer_store.append_message(
            SCOPE, topic, "event-1", "同一事件重放", observed_at=at(15), now=at(15),
        )
    with pytest.raises(IntegrityError):
        await buffer_store.append_message(
            SCOPE, None, "event-1", "并发重复分类", observed_at=at(15), now=at(15),
            new_title="不能留下空话题",
        )
    (active,) = await buffer_store.list_active(SCOPE, "topic", now=at(16), limit=10)
    assert active.expires_at == at(17).replace(tzinfo=None)
    assert await buffer_store.list_active(
        OTHER_SCOPE, "message", topic_id=topic, now=at(16), limit=10,
    ) == []

    await buffer_store.append_message(
        SCOPE, topic, "event-2", "下次也是周五", observed_at=at(16), now=at(16),
    )
    messages = await buffer_store.list_active(
        SCOPE, "message", topic_id=topic, now=at(24), limit=10,
    )
    assert [row.source_event_id for row in messages] == ["event-2", "event-1"]
    assert await buffer_store.list_active(SCOPE, "topic", now=at(25), limit=10) == []
    assert await buffer_store.list_active(
        SCOPE, "message", topic_id=topic, now=at(25), limit=10,
    ) == []
    with pytest.raises(LookupError):
        await buffer_store.append_message(
            SCOPE, topic, "event-3", "不能复活", observed_at=at(25), now=at(25),
        )


@pytest.mark.asyncio
async def test_ttl_expires_at_source_deadline_and_cannot_be_replayed(
    buffer_store: MemoryBufferStore,
) -> None:
    """延迟写入不延后实时内容到期，过期重放在物理清理之后也无效。"""
    ttl = timedelta(minutes=10)
    await buffer_store.put_ttl(SCOPE, "weather", "有雨", observed_at=START, now=at(5), ttl=ttl)
    (active,) = await buffer_store.list_active(SCOPE, "ttl", now=at(9), limit=10)
    assert active.content == "有雨" and active.topic_id is None
    assert await buffer_store.list_active(SCOPE, "ttl", now=at(10), limit=10) == []
    assert await buffer_store.purge_expired(now=at(10), limit=1) == 1
    with pytest.raises(ValueError, match="超出有效时间"):
        await buffer_store.put_ttl(
            SCOPE, "weather", "有雨", observed_at=START, now=at(10), ttl=ttl,
        )


@pytest.mark.asyncio
async def test_cleanup_removes_topic_children_before_parent(
    buffer_store: MemoryBufferStore,
) -> None:
    """话题先到期时子消息立即不可见，批量清理保留其他活跃话题。"""
    expired = await buffer_store.create_topic(SCOPE, "旧话题", now=START)
    await buffer_store.append_message(
        SCOPE, expired, "event-1", "旧消息", observed_at=START, now=START,
    )
    live = await buffer_store.create_topic(OTHER_SCOPE, "新话题", now=at(5))
    assert await buffer_store.list_active(
        SCOPE, "message", topic_id=expired, now=at(10), limit=10,
    ) == []
    assert await buffer_store.purge_expired(now=at(10), limit=1) == 2
    assert await buffer_store.purge_expired(now=at(10), limit=1) == 0
    (active,) = await buffer_store.list_active(OTHER_SCOPE, "topic", now=at(10), limit=10)
    assert active.id == live
