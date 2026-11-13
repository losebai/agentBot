"""本地队列数据库的事务、取消和线程边界。"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from importlib.metadata import distribution
from pathlib import Path
from typing import TypeVar

from agent_bot.database_pool import finish_database_write
from agent_bot.services.chat_timing import chat_stage

_T = TypeVar("_T")


class SqliteQueueBusyError(RuntimeError):
    """仅表示可重试的 SQLite 写锁竞争，不包含结构或权限错误。"""


def queue_schema_sql() -> str:
    """从安装资源读取与发布包一致的独立队列结构。"""
    return distribution("taobot").locate_file(
        "agent_bot/resources/agent_bot_queue_init.sqlite.sql",
    ).read_text(encoding="utf-8")


def initialize_queue_database(path: str) -> None:
    """显式选择本地队列后创建文件和幂等结构，绝不触碰主配置库。"""
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target, timeout=5)
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(queue_schema_sql())
    finally:
        connection.close()


def _transaction(path: str, callback: Callable[[sqlite3.Connection], _T]) -> _T:
    """只打开已初始化的文件，统一提交、回滚及释放连接。"""
    connection = sqlite3.connect(
        Path(path).expanduser().resolve().as_uri() + "?mode=rw", uri=True, timeout=5,
    )
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            # 读改写共享同一写锁，去重、容量及取消合并不产生丢失更新。
            with chat_stage("queue_db_lock"):
                connection.execute("BEGIN IMMEDIATE")
            with chat_stage("queue_db_callback", operation=callback.__name__):
                return callback(connection)
    except sqlite3.OperationalError as error:
        if getattr(error, "sqlite_errorcode", 0) & 0xFF in {
            sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED,
        }:
            raise SqliteQueueBusyError("本地队列数据库忙") from error
        raise
    finally:
        connection.close()


async def run_sqlite(path: str, callback: Callable[[sqlite3.Connection], _T]) -> _T:
    """异步调度数据库回调，复用取消后等待事务及线程释放的统一边界。"""
    with chat_stage("queue_db"):
        return await finish_database_write(lambda: _transaction(path, callback))
