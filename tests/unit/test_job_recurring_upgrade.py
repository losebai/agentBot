"""周期增量验证旧任务保留、双后端初始化一致及 MySQL 已提交 DDL 的恢复。"""

import sqlite3

import pytest
from tests.unit.test_database_upgrade import (
    legacy_database,  # noqa: F401
    query,
    resource,
    without_job_recurring,
    without_knowledge_review_index,
)
from tests.unit.test_database_upgrade_mysql import mysql_factory

from agent_bot.database_upgrade import MIGRATIONS, UpgradeError, upgrade_database
from agent_bot.settings import DatabaseParams


def old_resource(name):
    """完整旧 0.6.3 尚未包含周期字段，其他已发布结构均保留。"""
    script = resource(name)
    return (without_job_recurring(without_knowledge_review_index(script))
            if name == 'agent_bot_init.sqlite.sql' else script)


def test_existing_063_recurring_upgrade_preserves_oneshot_and_matches_new_database(
    legacy_database,  # noqa: F811
):
    """显式建立0.6.3基线后补齐周期结构，旧任务保持一次性，重启零变更。"""
    old_steps = tuple(item for item in MIGRATIONS if item.name != 'job-recurring-v1')
    upgrade_database(legacy_database, target_version='0.6.3', migrations=old_steps,
                     read_resource=old_resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute("INSERT INTO agent_bot_job_owner VALUES ('owner')")
        connection.execute(
            "INSERT INTO agent_bot_job(id,owner_key,deduplication_key,bot_id,session_id,"
            "sender_id,scene,model,system_prompt,prompt,status,run_at,created_at,result) "
            "VALUES ('old','owner','old','10001','s','10002','private','model:1',"
            "'原提示','原任务','SUCCEEDED','2026-11-01','2026-11-01','原结果')")
    result = upgrade_database(legacy_database, read_resource=resource)
    assert result.previous_version == '0.6.3'
    assert result.applied == ('job-recurring-v1', 'knowledge-review-index-v1')
    assert query(legacy_database, 'SELECT prompt,result,schedule_id,repeat_interval_seconds,'
                 'repeat_enabled FROM agent_bot_job') == [('原任务', '原结果', None, None, 0)]
    with sqlite3.connect(legacy_database.sqlite_path) as upgraded, sqlite3.connect(
        ':memory:',
    ) as new:
        new.executescript(resource('agent_bot_init.sqlite.sql'))
        assert upgraded.execute('PRAGMA table_info(agent_bot_job)').fetchall() == (
            new.execute('PRAGMA table_info(agent_bot_job)').fetchall())
        assert upgraded.execute('PRAGMA index_info(uk_job_schedule_run)').fetchall() == (
            new.execute('PRAGMA index_info(uk_job_schedule_run)').fetchall())
    assert upgrade_database(legacy_database, read_resource=resource).applied == ()


@pytest.mark.parametrize('stage', [
    'schedule_id', 'repeat_interval_seconds', 'repeat_enabled', 'index',
])
def test_mysql_recurring_upgrade_resumes_each_committed_statement(
    legacy_database, stage,  # noqa: F811
):
    """每条 DDL 后中断均只补缺失项，索引与业务旧数据保持完整。"""
    connect, state = mysql_factory(legacy_database, fail_recurring_stage=stage)
    params = DatabaseParams(backend='mysql', database='offline')
    with pytest.raises(UpgradeError, match='job-recurring-v1'):
        upgrade_database(params, connect=connect, read_resource=resource)
    assert upgrade_database(params, connect=connect, read_resource=resource).applied == (
        'job-recurring-v1', 'knowledge-review-index-v1')
    for column in ('schedule_id', 'repeat_interval_seconds', 'repeat_enabled'):
        assert sum(f'ADD COLUMN {column} ' in event for event in state.events) == 1
    assert sum(event.startswith('CREATE UNIQUE INDEX uk_job_schedule_run')
               for event in state.events) == 1
    assert query(legacy_database, 'SELECT value FROM private_business') == [('must-preserve',)]
    assert upgrade_database(params, connect=connect, read_resource=resource).applied == ()


def test_applied_recurring_index_corruption_stops_startup(legacy_database):  # noqa: F811
    """已有成功流水仍核对唯一性，不能接受允许重复周期执行的普通索引。"""
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute('DROP INDEX uk_job_schedule_run')
        connection.execute('CREATE INDEX uk_job_schedule_run ON agent_bot_job(schedule_id,run_at)')
    with pytest.raises(UpgradeError, match='Job 周期唯一索引'):
        upgrade_database(legacy_database, read_resource=resource)
