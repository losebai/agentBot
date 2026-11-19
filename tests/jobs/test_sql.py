"""增量与新库脚本必须一致，DDL 只静态核对、不连接数据库。"""

import re
from pathlib import Path

from tests.media.test_sql import definitions, normalized

from agent_bot.sql_scripts import read_sql_file


def test_recovery_schema_matches_new_database_in_both_backends():
    """恢复增量与新库的字段、约束和索引一致，重复升级不改变结构。"""
    import sqlite3

    root = Path(__file__).resolve().parents[2] / "sql"
    migration = definitions(read_sql_file(root / "mysql/v0.6.2.sql#job-recovery"))
    initial = definitions((root / "agent_bot_init.sql").read_text("utf-8"))
    assert normalized(",".join(migration["agent_bot_job_attempt"])) == normalized(
        ",".join(initial["agent_bot_job_attempt"]),
    )
    with sqlite3.connect(":memory:") as connection:
        connection.executescript((root / "agent_bot_init.sqlite.sql").read_text("utf-8"))
        before = connection.execute(
            "SELECT name,sql FROM sqlite_master WHERE tbl_name='agent_bot_job_attempt' "
            "ORDER BY name",
        ).fetchall()
        connection.execute("DROP TABLE agent_bot_job_attempt")
        for _ in range(2):
            connection.executescript(read_sql_file(root / "sqlite/v0.6.2.sql#job-recovery"))
        assert connection.execute(
            "SELECT name,sql FROM sqlite_master WHERE tbl_name='agent_bot_job_attempt' "
            "ORDER BY name",
        ).fetchall() == before


def test_incremental_jobs_schema_is_comment_complete_and_matches_initialization():
    """确认只有新增表、中文表列说明，以及幂等和所有者外键约束。"""
    root = Path(__file__).resolve().parents[2]
    sql = read_sql_file(root / "sql/script/mysql/v0.5.5.sql#python-jobs-auto-speak")
    tables = definitions(sql)
    unified = definitions((root / "sql/agent_bot_init.sql").read_text("utf-8"))
    assert set(tables) == {"agent_bot_job_owner", "agent_bot_job", "agent_bot_auto_speak_decision"}
    statements = re.sub(r"'[^']*'", "''", re.sub(r"--[^\n]*", "", sql))
    assert not re.search(r"\b(DROP|TRUNCATE|DELETE|INSERT|ALTER)\b", statements, re.I)
    assert len(re.findall(r"COMMENT='[^']*[\u4e00-\u9fff][^']*'", sql)) == 3
    for name, declarations in tables.items():
        expected = normalized(",".join(unified[name]))
        if name == "agent_bot_job":
            expected = normalized(','.join(declaration for declaration in unified[name]
                if not any(key in declaration for key in (
                    'agent_code', 'execution_context', 'schedule_id', 'repeat_interval_seconds',
                    'repeat_enabled', 'uk_job_schedule_run',
                ))))
        assert normalized(",".join(declarations)) == expected
        for declaration in declarations:
            if declaration.strip().split()[0].upper() not in {
                "KEY",
                "PRIMARY",
                "UNIQUE",
                "CONSTRAINT",
            }:
                assert re.search(r"COMMENT '[^']*[\u4e00-\u9fff][^']*'", declaration)
    assert "UNIQUE KEY" in sql and "(deduplication_key)" in sql
    assert "REFERENCES agent_bot_job_owner" in sql



def test_job_agent_migration_adds_columns_and_matches_initialization():
    """增量升级后的字段、默认值和可空性与新库一致，历史值保留。"""
    import sqlite3

    root = Path(__file__).resolve().parents[2] / "sql"
    script = (root / "agent_bot_init.sqlite.sql").read_text("utf-8")
    with sqlite3.connect(":memory:") as fresh, sqlite3.connect(":memory:") as upgraded:
        fresh.executescript(script)
        old = script.replace("    agent_code TEXT COLLATE NOCASE NULL,\n", "").replace(
            "    execution_context TEXT NULL CHECK "
            "(execution_context IS NULL OR json_valid(execution_context)),\n",
            "")
        upgraded.executescript(old)
        upgraded.execute("INSERT INTO agent_bot_job_owner(owner_key) VALUES ('legacy')")
        upgraded.execute(
            "INSERT INTO agent_bot_job(id,owner_key,deduplication_key,bot_id,session_id,"
            "sender_id,scene,model,system_prompt,prompt,status,run_at,created_at) "
            "VALUES ('old','legacy','old','10001','s','10002','private','model:1',"
            "'原提示','原任务','PENDING','2026-11-01 00:00:00','2026-11-01 00:00:00')")
        upgraded.executescript(read_sql_file(root / "sqlite/v0.6.3.sql#job-agent-execution"))
        assert upgraded.execute(
            "SELECT prompt,system_prompt,agent_code,execution_context FROM agent_bot_job"
        ).fetchall() == [("原任务", "原提示", None, None)]
        expected = {row[1]: row[2:] for row in fresh.execute("PRAGMA table_info(agent_bot_job)")}
        actual = {row[1]: row[2:] for row in upgraded.execute("PRAGMA table_info(agent_bot_job)")}
        assert actual == expected
