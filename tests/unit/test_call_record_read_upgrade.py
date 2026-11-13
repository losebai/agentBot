"""读取优化补迁移验证历史保留、初始化一致性及 MySQL 隐式提交后恢复。"""

import sqlite3

import pytest
from tests.unit.test_database_upgrade import (
    legacy_database,  # noqa: F401
    query,
    resource,
    without_call_read_indexes,
    without_knowledge_review_index,
)
from tests.unit.test_database_upgrade_mysql import mysql_factory

from agent_bot.database_upgrade import MIGRATIONS, UpgradeError, upgrade_database
from agent_bot.settings import DatabaseParams


def old_resource(name):
    """模拟只有本次补迁移尚未发布的完整 0.6.3 初始化资源。"""
    script = resource(name)
    return (without_call_read_indexes(without_knowledge_review_index(script))
            if name == "agent_bot_init.sqlite.sql" else script)


def test_read_indexes_upgrade_existing_063_preserves_records(legacy_database):  # noqa: F811
    """显式建立0.6.3基线后补齐索引，历史正文不变且第二次启动零变更。"""
    old_steps = tuple(item for item in MIGRATIONS if item.name != "call-record-read-indexes-v1")
    upgrade_database(legacy_database, target_version="0.6.3", migrations=old_steps,
                     read_resource=old_resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute(
            "INSERT INTO agent_bot_call_record(type,source,source_id,status,content,data) "
            "VALUES ('ordinary','old','1','completed','保留正文',"
            "'{\"call_origin\":\"failure_explanation\"}')"
        )
    result = upgrade_database(legacy_database, read_resource=resource)
    assert result.previous_version == "0.6.3"
    assert result.applied == ("call-record-read-indexes-v1", "knowledge-review-index-v1")
    assert query(legacy_database,
                 "SELECT content,is_failure_explanation FROM agent_bot_call_record") == [
        ("保留正文", 1),
    ]
    with sqlite3.connect(legacy_database.sqlite_path) as upgraded, sqlite3.connect(
        ":memory:",
    ) as fresh:
        fresh.executescript(resource("agent_bot_init.sqlite.sql"))
        assert upgraded.execute("PRAGMA table_xinfo(agent_bot_call_record)").fetchall() == (
            fresh.execute("PRAGMA table_xinfo(agent_bot_call_record)").fetchall()
        )
        for name in ("idx_call_visible_system_time", "idx_call_session_request"):
            assert upgraded.execute(f"PRAGMA index_info({name})").fetchall() == (
                fresh.execute(f"PRAGMA index_info({name})").fetchall()
            )
    assert upgrade_database(legacy_database, read_resource=resource).applied == ()


@pytest.mark.parametrize("damage", ["column", "index"])
def test_read_index_corruption_stops_startup(legacy_database, damage):  # noqa: F811
    """已登记成功也持续核验索引与生成列，错误结构不能静默作为正常库运行。"""
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute("DROP INDEX idx_call_visible_system_time")
        if damage == "column":
            connection.execute(
                "ALTER TABLE agent_bot_call_record DROP COLUMN is_failure_explanation"
            )
            connection.execute(
                "ALTER TABLE agent_bot_call_record ADD is_failure_explanation INTEGER"
            )
    with pytest.raises(UpgradeError, match="调用记录读取"):
        upgrade_database(legacy_database, read_resource=resource)


@pytest.mark.parametrize("stage", ["column", "visible_system_time", "session_request"])
def test_mysql_read_indexes_resume_committed_ddl(legacy_database, stage):  # noqa: F811
    """每条 DDL 提交后中断均可恢复，只补缺失项，不重复 ADD 或 CREATE。"""
    connect, state = mysql_factory(legacy_database, fail_read_stage=stage)
    params = DatabaseParams(backend="mysql", database="offline")
    with pytest.raises(UpgradeError, match="call-record-read-indexes-v1"):
        upgrade_database(params, connect=connect, read_resource=resource)
    assert query(legacy_database, "SELECT status FROM agent_bot_schema_migration "
                 "WHERE migration_id='call-record-read-indexes-v1'") == [("failed",)]
    result = upgrade_database(params, connect=connect, read_resource=resource)
    assert result.applied == ("call-record-read-indexes-v1", "job-recurring-v1",
                              "knowledge-review-index-v1")
    assert sum("ADD COLUMN is_failure_explanation" in event for event in state.events) == 1
    for name in ("idx_call_visible_system_time", "idx_call_session_request"):
        assert sum(event.startswith(f"CREATE INDEX {name}") for event in state.events) == 1
    assert query(legacy_database, "SELECT value FROM private_business") == [("must-preserve",)]
    assert upgrade_database(params, connect=connect, read_resource=resource).applied == ()
