"""审核索引使用独立库验证同版本升级、结构核验及 MySQL 已提交 DDL 恢复。"""

import sqlite3

import pytest
from tests.unit.test_database_upgrade import (
    legacy_database,  # noqa: F401
    query,
    resource,
    without_knowledge_review_index,
)
from tests.unit.test_database_upgrade_mysql import mysql_factory

from agent_bot.database_upgrade import MIGRATIONS, UpgradeError, upgrade_database
from agent_bot.settings import DatabaseParams
from agent_bot.sqlite_database import SqliteConnection


def old_resource(name):
    """模拟已发布但尚未包含审核索引的 0.6.4 安装包。"""
    script = resource(name)
    return without_knowledge_review_index(script) if name == 'agent_bot_init.sqlite.sql' else script


def test_existing_064_review_upgrade_preserves_data_and_matches_fresh(legacy_database):  # noqa: F811
    """版本号相同也补登记增量，审核状态自动投影，原始正文不变，重启零 DDL。"""
    previous = tuple(item for item in MIGRATIONS if item.name != 'knowledge-review-index-v1')
    upgrade_database(legacy_database, target_version='0.6.4', migrations=previous,
                     read_resource=old_resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute(
            "INSERT INTO agent_bot_call_record(type,source,source_id,status,content,data) "
            "VALUES ('ordinary','old','1','completed','保留正文',"
            "'{\"knowledge_review\":{\"status\":\"pending\"}}')")
    result = upgrade_database(legacy_database, read_resource=resource)
    assert result.previous_version == '0.6.4'
    assert result.current_version == '0.6.6'
    assert result.applied == ('knowledge-review-index-v1',)
    assert query(legacy_database,
                 'SELECT content,knowledge_review_status FROM agent_bot_call_record') == [
        ('保留正文', 'pending'),
    ]
    with sqlite3.connect(legacy_database.sqlite_path) as upgraded, sqlite3.connect(
        ':memory:',
    ) as new:
        new.executescript(resource('agent_bot_init.sqlite.sql'))
        assert upgraded.execute('PRAGMA table_xinfo(agent_bot_call_record)').fetchall() == (
            new.execute('PRAGMA table_xinfo(agent_bot_call_record)').fetchall())
        assert upgraded.execute('PRAGMA index_info(idx_call_knowledge_review)').fetchall() == (
            new.execute('PRAGMA index_info(idx_call_knowledge_review)').fetchall())
    statements = []

    def connect(**kwargs):
        """记录独立数据库实际执行语句，验证已有流水不会重建索引。"""
        connection = SqliteConnection(legacy_database.sqlite_path,
                                      cursorclass=kwargs['cursorclass'],
                                      autocommit=kwargs['autocommit'])
        connection._db.set_trace_callback(statements.append)
        return connection

    assert upgrade_database(legacy_database, connect=connect, read_resource=resource).applied == ()
    assert not any(sql.startswith(('ALTER', 'CREATE', 'DROP')) for sql in statements)


@pytest.mark.parametrize('damage', ['column', 'expression', 'index', 'unique', 'partial'])
def test_review_structure_corruption_stops_startup(legacy_database, damage):  # noqa: F811
    """不能接受普通列、错误状态投影、缺失或改变约束的同名索引。"""
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute('DROP INDEX idx_call_knowledge_review')
        if damage in ('column', 'expression'):
            connection.execute(
                'ALTER TABLE agent_bot_call_record DROP COLUMN knowledge_review_status')
            definition = 'TEXT' if damage == 'column' else (
                "TEXT GENERATED ALWAYS AS (json_extract(data, '$.wrong.status')) VIRTUAL")
            connection.execute('ALTER TABLE agent_bot_call_record ADD knowledge_review_status '
                               + definition)
        elif damage == 'unique':
            connection.execute('CREATE UNIQUE INDEX idx_call_knowledge_review '
                               'ON agent_bot_call_record(knowledge_review_status,id)')
        elif damage == 'partial':
            connection.execute('CREATE INDEX idx_call_knowledge_review '
                               "ON agent_bot_call_record(knowledge_review_status,id) WHERE id>10")
    with pytest.raises(UpgradeError, match='知识审核'):
        upgrade_database(legacy_database, read_resource=resource)


@pytest.mark.parametrize('stage', ['column', 'index'])
def test_mysql_review_resumes_committed_ddl(legacy_database, stage):  # noqa: F811
    """每条 DDL 后中断均只补缺失项，不重写业务记录或重复执行已提交语句。"""
    connect, state = mysql_factory(legacy_database, fail_review_stage=stage)
    params = DatabaseParams(backend='mysql', database='offline')
    with pytest.raises(UpgradeError, match='knowledge-review-index-v1'):
        upgrade_database(params, connect=connect, read_resource=resource)
    assert query(legacy_database, 'SELECT status FROM agent_bot_schema_migration '
                 "WHERE migration_id='knowledge-review-index-v1'") == [('failed',)]
    assert upgrade_database(params, connect=connect, read_resource=resource).applied == (
        'knowledge-review-index-v1',)
    assert sum('ADD COLUMN knowledge_review_status' in event for event in state.events) == 1
    assert sum(event.startswith('CREATE INDEX idx_call_knowledge_review')
               for event in state.events) == 1
    assert query(legacy_database, 'SELECT value FROM private_business') == [('must-preserve',)]
    assert upgrade_database(params, connect=connect, read_resource=resource).applied == ()


def test_fresh_schema_registers_review_without_duplicate_ddl(tmp_path):
    """完整初始化已具备生成列和索引，首次启动只核验并登记增量流水。"""
    params = DatabaseParams(backend='sqlite', sqlite_path=str(tmp_path / 'fresh.sqlite3'))
    with sqlite3.connect(params.sqlite_path) as connection:
        connection.executescript(resource('agent_bot_init.sqlite.sql'))
    assert 'knowledge-review-index-v1' in upgrade_database(
        params, read_resource=resource).applied
    assert upgrade_database(params, read_resource=resource).applied == ()
