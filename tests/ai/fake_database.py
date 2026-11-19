"""SQLite 支撑的离线 DB-API 替身，真实验证约束与事务，不连接外部 MySQL。"""

import sqlite3
import threading
from contextlib import suppress
from datetime import datetime
from pathlib import Path

import pymysql

from agent_bot.sql_scripts import read_sql_file


class Cursor:
    def __init__(self, connection):
        self.cursor = connection.cursor()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.cursor.close()

    def execute(self, sql, parameters=()):
        sql = sql.replace("%s", "?").replace("FOR UPDATE", "")
        try:
            self.cursor.execute(
                sql,
                tuple(
                    value.isoformat(sep=" ") if isinstance(value, datetime) else value
                    for value in parameters
                ),
            )
        except sqlite3.IntegrityError as error:
            raise pymysql.IntegrityError(1062, "offline constraint") from error
        except sqlite3.OperationalError as error:
            raise pymysql.OperationalError(1146, "offline schema") from error
        return self.cursor.rowcount

    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row else None

    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()]

    @property
    def lastrowid(self):
        return self.cursor.lastrowid


class Connection:
    def __init__(self, database):
        self.db = database
        database.lock.acquire()

    def cursor(self):
        return Cursor(self.db.connection)

    def begin(self):
        self.db.connection.execute("BEGIN")

    def commit(self):
        self.db.connection.commit()

    def rollback(self):
        self.db.connection.rollback()

    def close(self):
        self.db.lock.release()


class FakeDatabase:
    """共享单个受锁保护的内存库，安装与真实调用归档一致的增量结构。"""

    def __init__(self):
        """初始化目录及归档结构，读取优化生成列和索引同样由实际 SQL 创建。"""
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(":memory:", check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE agent_bot_ai_provider (
            id INTEGER PRIMARY KEY, name TEXT UNIQUE, protocol TEXT, base_url TEXT,
            user_agent TEXT NOT NULL DEFAULT '',
            credential TEXT, credential_required INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER, description TEXT, revision INTEGER,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE agent_bot_ai_model (
            id INTEGER PRIMARY KEY, alias TEXT UNIQUE COLLATE BINARY, upstream_model TEXT,
            provider_id INTEGER REFERENCES agent_bot_ai_provider(id), enabled INTEGER,
            revision INTEGER, created_at TEXT, updated_at TEXT);
        CREATE TABLE agent_bot_ai_session (
            execution_id TEXT PRIMARY KEY, session_id TEXT, request_id TEXT,
            configured_model TEXT, model TEXT, status TEXT, duration_ms INTEGER,
            usage TEXT, created_at TEXT, error_code TEXT, prompt TEXT, content TEXT);
        """)
        # 统一记录参与原存储事务，替身同样安装真实增量结构。
        self.connection.executescript(
            read_sql_file(Path('sql/script/sqlite/v0.5.5.sql#unified-call-records'))
        )
        # 分类生成列及索引与真实升级一致，测试不再依赖运行时 JSON 分类表达式。
        self.connection.executescript(
            read_sql_file(Path('sql/sqlite/v0.6.2.sql#call-record-classification'))
        )
        # 读取索引与真实升级一致，列表不再扫描 JSON，关联详情精确定位会话请求。
        self.connection.executescript(
            read_sql_file(Path('sql/sqlite/v0.6.3.sql#call-record-read-indexes'))
        )
        # 审核队列由生成列投影状态，离线替身也使用实际迁移验证自动更新。
        self.connection.executescript(
            read_sql_file(Path('sql/sqlite/v0.6.4.sql#knowledge-review-index'))
        )

    def connect(self, **kwargs):
        return Connection(self)

    def close(self):
        with suppress(Exception):
            self.connection.close()
