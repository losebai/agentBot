"""验证性能日志在默认服务日志管道可见，不依赖测试临时提升标准日志级别。"""

import asyncio
import json
from time import monotonic

from nonebot.log import logger

from agent_bot.services.llm_timing import record_timing, timing_scope


def test_timing_reaches_service_log_sink_with_safe_structured_fields():
    """未设置根日志 INFO 时，MCP 冷连接计时仍通过 NoneBot 日志输出。"""
    captured = []
    sink = logger.add(lambda message: captured.append(message.record), level="INFO")
    try:
        record_timing("mcp_prepare", None, monotonic(), status="completed", reused=False)
    finally:
        logger.remove(sink)
    assert len(captured) == 1
    fields = json.loads(captured[0]["message"].split(" ", 1)[1])
    assert fields["stage"] == "mcp_prepare" and fields["request_id"] is None
    assert fields["duration_ms"] >= 0 and fields["reused"] is False
    assert set(fields) == {"stage", "request_id", "duration_ms", "status", "reused"}


async def test_scopes_isolate_concurrent_requests_and_restore_nested_identity(caplog):
    """并发请求与嵌套工具调用各用自己的标识，异常退出后恢复父级及默认值。"""
    ready, release = asyncio.Event(), asyncio.Event()

    async def nested():
        """子任务在父任务更换作用域后继续，不能误用另一请求的执行标识。"""
        with timing_scope("child"):
            ready.set()
            await release.wait()
            record_timing("model_http_attempt", None, monotonic(), status="completed")

    with timing_scope("parent"):
        task = asyncio.create_task(nested())
        try:
            await ready.wait()
            with timing_scope("other"):
                release.set()
                await task
                record_timing("model_http_attempt", None, monotonic(), status="completed")
            try:
                with timing_scope("failed-tool"):
                    raise ValueError("local failure")
            except ValueError:
                pass
            record_timing("model_http_attempt", None, monotonic(), status="completed")
        finally:
            release.set()
            await task
    record_timing("model_http_attempt", None, monotonic(), status="completed")
    fields = [record.llm_timing for record in caplog.records if hasattr(record, "llm_timing")]
    assert [item["request_id"] for item in fields] == ["child", "other", "parent", None]
