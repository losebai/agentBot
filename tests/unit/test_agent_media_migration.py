"""独立 SQLite 验证 Agent 媒体模型增量及旧 MOSS 配置迁移，不读取运行数据。"""

import re
import sqlite3
from pathlib import Path

import pymysql
import pytest

from agent_bot.database_upgrade import _upgrade_agent_media_models
from agent_bot.sqlite_database import SqliteConnection


@pytest.fixture
def media_connection(tmp_path):
    """只创建迁移直接依赖的旧表和引用数据，启用真实 SQLite 外键。"""
    path = tmp_path / "migration.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
        CREATE TABLE agent_bot_ai_model(id INTEGER PRIMARY KEY);
        INSERT INTO agent_bot_ai_model VALUES(1),(21),(22);
        CREATE TABLE agent_bot_agent(id INTEGER PRIMARY KEY,tools TEXT,revision INTEGER);
        INSERT INTO agent_bot_agent VALUES(1,'[]',3);
        CREATE TABLE chat_setting(config_key TEXT,config_value TEXT,tenant_id INTEGER);
        CREATE TABLE chat_setting_revision(id INTEGER PRIMARY KEY,revision INTEGER);
        INSERT INTO chat_setting_revision VALUES(1,5);
        """)
    connection = SqliteConnection(str(path), cursorclass=pymysql.cursors.DictCursor)
    try:
        yield connection
    finally:
        connection.close()


def migrate(connection):
    """只执行已登记的新媒体片段，避免依赖无关历史升级。"""
    resource = Path("sql/sqlite/v0.6.7.sql").read_text(encoding="utf-8")
    script = re.search(r"-- BEGIN agent-media-models\n(.*?)-- END agent-media-models",
                       resource, re.S)[1]
    _upgrade_agent_media_models(connection, "sqlite", script)


def test_media_columns_preserve_data_and_reject_dangling_model(media_connection):
    """增量可识别已新增列，保留原记录，外键拒绝不存在或仍在使用的模型。"""
    connection = media_connection
    migrate(connection)
    migrate(connection)
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM agent_bot_agent WHERE id=1")
        assert cursor.fetchone() == {
            "id": 1, "tools": "[]", "revision": 3, "image_model_id": None, "audio_model_id": None,
        }
        cursor.execute("UPDATE agent_bot_agent SET audio_model_id=22 WHERE id=1")
        with pytest.raises(pymysql.IntegrityError):
            cursor.execute("DELETE FROM agent_bot_ai_model WHERE id=22")
        with pytest.raises(pymysql.IntegrityError):
            cursor.execute("UPDATE agent_bot_agent SET image_model_id=999 WHERE id=1")

