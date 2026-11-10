"""详情批量读取保留完整关联、工具权限边界，并限制数据库往返次数。"""

import json
from unittest.mock import Mock

import pytest

from agent_bot.ai.call_records import CallRecordStore, legacy_record


@pytest.mark.parametrize("peer_count", [0, 8])
async def test_detail_reads_related_tools_in_one_snapshot(
    agent_database, agent_params, peer_count,
):
    """关联数量增长不增加连接或逐条查询，步骤仅归属于各自执行且清理凭据。"""
    connection = agent_database.connection
    connection.execute("INSERT INTO agent_bot_ai_provider(id,name) VALUES (1,'测试供应商')")
    connection.execute(
        "INSERT INTO agent_bot_ai_model(id,alias,upstream_model,provider_id) "
        "VALUES (1,'test','upstream',1)"
    )
    rows = []
    for number in range(peer_count + 2):
        execution_id = f"{number:032x}"
        # 最后一条来自其他会话，虽然请求字符串相同也不能参与详情关联。
        session = "other" if number == peer_count + 1 else "same"
        rows.append({**legacy_record({
            "id": number, "session_Id": session, "request_id": "request",
            "model": "upstream", "content": f"输入{number}", "replay_context": f"回答{number}",
            "data": {"toolCalls": [], "configured_model": "model:1",
                     "usage": {"prompt_tokens": number, "completion_tokens": 1}},
        }, "python:agent_bot_agent_run"), "execution_id": execution_id})
        connection.execute(
            "INSERT INTO agent_bot_agent_run(execution_id) VALUES (?)", (execution_id,),
        )
        for sequence, kind in enumerate(("model", "tool_start", "tool_result")):
            connection.execute(
                "INSERT INTO agent_bot_agent_step(execution_id,sequence,turn,kind,status,"
                "duration_ms,summary,arguments,result) VALUES (?,?,1,?,'completed',1,'执行',?,?)",
                (execution_id, sequence, kind,
                 json.dumps({"query": str(number), "token": "不能暴露"}),
                 json.dumps({"number": number})),
            )
    connection.commit()
    store = CallRecordStore(agent_params, connect=agent_database.connect)
    # 旧来源即使携带相同执行 ID，也不能冒领真实 Agent 的工具步骤。
    ordinary = {**rows[0], "source": "legacy", "source_id": "legacy",
                "type": "ordinary", "content": "历史输入"}
    await store.import_batch([*rows, ordinary])
    id = connection.execute(
        "SELECT id FROM agent_bot_call_record WHERE source_id='0'"
    ).fetchone()[0]
    connect = Mock(wraps=agent_database.connect)
    store.connect = connect
    queries = []
    connection.set_trace_callback(queries.append)
    try:
        detail = await store.get_call(id)
    finally:
        connection.set_trace_callback(None)
    assert connect.call_count == 1
    assert len([sql for sql in queries if sql.startswith("SELECT")]) == 4
    assert detail.related_records[-1].source == "legacy"
    assert detail.related_records[-1].tool_steps == []
    records = [detail, *detail.related_records[:-1]]
    assert len(records) == peer_count + 1
    for number, record in enumerate(records):
        assert record.session_Id == "same"
        assert record.content == f"输入{number}"
        assert record.replay_context == f"回答{number}"
        assert record.provider_name == "测试供应商"
        assert record.usage.total_tokens == number + 1
        assert [step.kind for step in record.tool_steps] == ["tool_start", "tool_result"]
        assert all(step.arguments == {"query": str(number)} for step in record.tool_steps)
        assert all(step.result == {"number": number} for step in record.tool_steps)
        assert "不能暴露" not in record.model_dump_json()
        if record is not detail:
            assert not record.related_records
