"""原调用失败与失败说明分别保存，同一次用户请求的详情关联展示。"""

from datetime import datetime

import pytest

from agent_bot.ai.call_origin import failure_explanation_scope, failure_parent_request
from agent_bot.ai.call_records import CallRecordStore
from agent_bot.ai.contracts import SessionWrite, TokenUsage
from agent_bot.ai.sessions import AiSessionStore


@pytest.mark.parametrize("has_original", [False, True])
async def test_failure_preserves_original_and_links_explanation(
    ai_params, ai_database, has_original,
):
    """准备阶段缺档和输出校验失败均有失败记录，说明成功不覆盖失败原文与用量。"""
    sessions = AiSessionStore(ai_params, connect=ai_database.connect)
    records = CallRecordStore(ai_params, connect=ai_database.connect)

    async def save(key, request_id, content):
        """直接写离线归档，独立执行ID保留真实调用边界。"""
        await sessions.save(SessionWrite(
            execution_id=key * 32, session_id="s", request_id=request_id,
            configured_model="model:1", model="test", status="completed", duration_ms=12,
            usage=TokenUsage(total_tokens=5), created_at=datetime(2026, 11, 10),
            prompt="原始输入", content=content,
            request_context={"messages": [{"role": "user", "content": "原始输入"}]},
        ))

    if has_original:
        await save("a", "qq-request", "不合协议的原输出")
    for _ in range(2):
        await records.record_failure(
            "s", "qq-request", "原始输入", error_code="AI_RESPONSE_INVALID",
            error_type="ChatAiProtocolError", completed_tool_calls=2,
            request_context={"prompt": "原始输入", "token": "不能归档的凭据"},
        )
    async with failure_explanation_scope("qq-request"):
        await save("b", "qq-request-failure", "这次模型返回格式错误，未完成原请求。")
    assert failure_parent_request.get() is None
    # 同一请求字符串出现在其他会话，也不能被跨会话详情捞出。
    await sessions.save(SessionWrite(
        execution_id="c" * 32, session_id="other", request_id="qq-request-failure",
        configured_model="m", model="m", status="completed", duration_ms=1,
        usage=TokenUsage(), created_at=datetime(2026, 11, 10), prompt="别人的输入",
        content="别人的回复",
    ))
    page = await records.list_calls(session_id="s", category="conversation")
    assert len(page.items) == 1
    assert (await records.count_calls(session_id="s", category="conversation")).total == 1
    detail = await records.get_call(page.items[0].id)
    assert detail.status == "failed"
    assert detail.content == "原始输入"
    assert detail.data["failure"]["completed_tool_calls"] == 2
    assert detail.data["error_code"] == "AI_RESPONSE_INVALID"
    if has_original:
        assert detail.replay_context == "不合协议的原输出"
        assert detail.usage.total_tokens == 5
    else:
        assert "token" not in detail.request_context
        assert detail.model is None
    assert len(detail.related_records) == 1
    explanation = detail.related_records[0]
    assert explanation.status == "completed"
    assert explanation.replay_context == "这次模型返回格式错误，未完成原请求。"
    assert explanation.data["parent_request_id"] == "qq-request"
    assert not explanation.related_records
    reverse = await records.get_call(explanation.id)
    assert [row.id for row in reverse.related_records] == [detail.id]
