"""验证业务请求计时跨线程、取消传播和发送阶段的独立边界。"""

import asyncio

import pytest

from agent_bot.database_pool import finish_database_write
from agent_bot.services.chat_timing import chat_stage, chat_timing_scope
from agent_bot.services.llm_timing import timing_scope


async def test_business_identity_survives_model_scope_and_io_thread(caplog):
    """模型执行标识不能覆盖 QQ 标识，异步数据库回调仍关联正确的业务请求。"""
    def read():
        """模拟线程内数据库阶段，不执行外部 I/O。"""
        with chat_stage("session_db_read"):
            return 42

    with chat_timing_scope("qq-request"), timing_scope("model-execution"):
        assert await finish_database_write(read) == 42
    with chat_stage("outside_request"):
        pass
    fields = [record.chat_timing for record in caplog.records if hasattr(record, "chat_timing")]
    assert {row["stage"] for row in fields} == {"database_worker_wait", "session_db_read"}
    assert all(row["request_id"] == "qq-request" for row in fields)


@pytest.mark.parametrize("error", [RuntimeError("正文及密钥"), asyncio.CancelledError()])
def test_timing_preserves_errors_without_logging_payload(caplog, error):
    """失败及取消原样传播，计时只记录类型，不能记录敏感异常正文。"""
    with pytest.raises(type(error)), chat_timing_scope("qq-request"):
        with chat_stage("onebot_send"):
            raise error
    fields = [record.chat_timing for record in caplog.records if hasattr(record, "chat_timing")]
    assert fields[-1]["status"] == (
        "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
    )
    assert fields[-1]["error_type"] == type(error).__name__
    assert "正文及密钥" not in caplog.text
