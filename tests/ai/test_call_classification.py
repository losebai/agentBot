"""分类索引保留历史识别规则，并让精确计数不再读取归档 JSON。"""

import json
import sqlite3
from pathlib import Path

import pytest

from agent_bot.ai.call_records import CallRecordStore, _call_conditions, legacy_record
from agent_bot.sql_scripts import read_sql_file, split_sql

ROOT = Path(__file__).resolve().parents[2] / "sql"


@pytest.mark.parametrize("category,kind,total", [
    ("conversation", None, 2), ("system", None, 3),
    ("system", "command", 2), ("system", "auto_speak", 1),
    ("conversation", "command", 0),
])
async def test_indexed_count_matches_pages_after_record_changes(
    ai_params, ai_database, category, kind, total,
):
    """写入、JSON 更新和删除即时更新索引，不依赖缓存或重新归档。"""
    store = CallRecordStore(ai_params, connect=ai_database.connect)
    await store.import_batch([
        legacy_record({"id": number, "session_Id": "indexed", "replay_context": "ok"}, "test")
        for number in range(6)
    ])
    connection = ai_database.connection
    connection.execute(
        "UPDATE agent_bot_call_record SET data=? WHERE source_id IN ('0','1')",
        (json.dumps({"system_kind": "command"}),),
    )
    connection.execute(
        "UPDATE agent_bot_call_record SET request_id='auto-decision-old' WHERE source_id='2'"
    )
    connection.execute("DELETE FROM agent_bot_call_record WHERE source_id='5'")
    connection.commit()
    filters = dict(category=category, system_kind=kind, session_id="indexed", status="completed")
    assert (await store.count_calls(**filters)).total == total
    assert len((await store.list_calls(**filters, page=1)).items) == total
    assert (await store.count_calls(category=category, system_kind=kind)).total == total


def test_count_uses_classification_index_without_json_functions(ai_database):
    """检查真实执行计划和字节码，避免只改返回值却仍在计数时全表解析。"""
    connection = ai_database.connection
    for category, kind in (("conversation", None), ("system", None),
                           ("system", "command"), ("system", "auto_speak")):
        _, conditions, args = _call_conditions(None, None, None, category, kind)
        sql = "SELECT COUNT(*) FROM agent_bot_call_record WHERE " + " AND ".join(conditions)
        sql = sql.replace("%s", "?")
        plan = connection.execute("EXPLAIN QUERY PLAN " + sql, args).fetchall()
        assert any("idx_call_visible_system_time" in row[3] for row in plan)
        instructions = connection.execute("EXPLAIN " + sql, args).fetchall()
        assert not any("json_extract" in str(row[5]).lower() for row in instructions)


async def test_failure_visibility_index_tracks_json_changes(ai_database, ai_params):
    """可见性随真实 JSON 写入及更新维护，隐藏子调用不影响原调用与精确计数。"""
    store = CallRecordStore(ai_params, connect=ai_database.connect)
    await store.import_batch([
        legacy_record({"id": number, "session_Id": "same", "replay_context": "原文",
                       "data": data}, "visibility")
        for number, data in enumerate([
            None, {}, {"call_origin": "failure_explanation"},
            {"call_origin": '"failure_explanation"'},
            {"call_origin": "automatic_decision", "system_kind": "command"},
        ])
    ])
    assert (await store.count_calls(category="conversation")).total == 2
    assert (await store.count_calls(category="system")).total == 1
    ai_database.connection.execute(
        "UPDATE agent_bot_call_record SET data=? WHERE source_id='1'",
        (json.dumps({"call_origin": "failure_explanation"}),),
    )
    ai_database.connection.commit()
    assert (await store.count_calls(category="conversation")).total == 1
    page = await store.list_calls(category="conversation", page=1)
    assert [row.source_id for row in page.items] == ["0"]


def test_related_records_use_exact_session_request_index(ai_database):
    """详情关联查询按会话和请求联合定位，不能退回整表或整个会话扫描。"""
    # 空表优化器会优先消除排序；使用同会话多请求的真实分布核对精确定位能力。
    ai_database.connection.executemany(
        "INSERT INTO agent_bot_call_record(session_Id,request_id,type,source,source_id,status) "
        "VALUES ('same',?,'ordinary','plan',?,'completed')",
        [(f"request-{number}", str(number)) for number in range(2000)],
    )
    ai_database.connection.execute("ANALYZE")
    plan = ai_database.connection.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM agent_bot_call_record "
        "WHERE session_Id=? AND request_id IN (?,?) AND id<>? ORDER BY create_time,id",
        ("same", "request", "request-failure", 1),
    ).fetchall()
    assert any("idx_call_session_request (session_Id=? AND request_id=?)" in row[3]
               for row in plan)


def test_increment_and_fresh_database_have_identical_classification():
    """旧库原地升级与新库生成列、索引一致，MySQL 和 SQLite 分类表达式相同。"""
    sqlite_script = read_sql_file(ROOT / "sqlite/v0.6.2.sql#call-record-classification")
    mysql_script = read_sql_file(ROOT / "mysql/v0.6.2.sql#call-record-classification")
    expression = sqlite_script.split("GENERATED ALWAYS AS (", 1)[1].split(") VIRTUAL", 1)[0]
    assert expression == mysql_script.split("GENERATED ALWAYS AS (", 1)[1].split(") VIRTUAL", 1)[0]
    with sqlite3.connect(":memory:") as connection:
        connection.executescript((ROOT / "agent_bot_init.sqlite.sql").read_text("utf-8"))
        columns = {row[1]: row[1:] for row in
                   connection.execute("PRAGMA table_xinfo(agent_bot_call_record)")}
        indexes = [row[2] for row in
                   connection.execute("PRAGMA index_info(idx_call_system_time)")]
        connection.execute("DROP INDEX idx_call_visible_system_time")
        connection.execute("DROP INDEX idx_call_system_time")
        connection.execute("ALTER TABLE agent_bot_call_record DROP COLUMN system_kind")
        connection.execute(
            "INSERT INTO agent_bot_call_record(type,source,source_id,status,data) "
            "VALUES ('ordinary','old','1','completed',?)",
            (json.dumps({"system_kind": "command"}),),
        )
        for statement in split_sql(sqlite_script):
            connection.execute(statement)
        assert {row[1]: row[1:] for row in
                connection.execute("PRAGMA table_xinfo(agent_bot_call_record)")} == columns
        assert [row[2] for row in
                connection.execute("PRAGMA index_info(idx_call_system_time)")] == indexes
        assert connection.execute("SELECT system_kind FROM agent_bot_call_record").fetchall() == [
            ("command",),
        ]


def test_auto_speak_origin_backfill_only_fills_missing(ai_database):
    """历史独立自动发言只补缺失来源，统一决策和其它来源保持原值，可重复执行。"""
    connection = ai_database.connection
    rows = [
        ("auto-decision-missing", "python:agent_bot_ai_session", "auto_speak", {}),
        ("auto-decision-classified", "python:agent_bot_ai_session", "auto_speak",
         {"call_origin": "automatic_decision"}),
        ("auto-decision-other-source", "python:agent_bot_agent_run", "auto_speak", {}),
        ("qq-summary-command", "python:agent_bot_ai_session", "ordinary", {}),
    ]
    for request_id, source, type, data in rows:
        connection.execute(
            "INSERT INTO agent_bot_call_record"
            "(request_id,source,source_id,type,status,data) VALUES (?,?,?,?,'completed',?)",
            (request_id, source, request_id, type, json.dumps(data)),
        )
    script = read_sql_file(ROOT / "sqlite/v0.7.3.sql#auto-speak-call-origin-v1")
    for _ in range(2):
        for statement in split_sql(script):
            connection.execute(statement)
    origins = dict(connection.execute(
        "SELECT source_id, JSON_EXTRACT(data, '$.call_origin') "
        "FROM agent_bot_call_record ORDER BY source_id"
    ))
    assert origins == {
        "auto-decision-classified": "automatic_decision",
        "auto-decision-missing": "auto_speak",
        "auto-decision-other-source": None,
        "qq-summary-command": None,
    }
