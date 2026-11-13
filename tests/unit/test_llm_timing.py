"""验证性能日志在默认服务日志管道可见，不依赖测试临时提升标准日志级别。"""

import asyncio
import json
from time import monotonic

from nonebot.log import logger

from agent_bot.services.llm_timing import record_timing, timing_scope, timing_snapshot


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
    """并发、子任务与嵌套调用独立收集，异常退出和快照修改都不能污染父请求。"""
    ready, release = asyncio.Event(), asyncio.Event()
    snapshots = {}

    async def nested():
        """子任务在父任务更换作用域后继续，不能误用另一请求的执行标识。"""
        with timing_scope("child"):
            ready.set()
            await release.wait()
            record_timing("model_http_attempt", None, monotonic(), status="completed")
            snapshots["child"] = timing_snapshot("child")
            assert timing_snapshot("parent") == ()

    with timing_scope("parent"):
        task = asyncio.create_task(nested())
        try:
            await ready.wait()
            with timing_scope("other"):
                release.set()
                await task
                record_timing("model_http_attempt", None, monotonic(), status="completed")
                snapshots["other"] = timing_snapshot("other")
            try:
                with timing_scope("failed-tool"):
                    raise ValueError("local failure")
            except ValueError:
                pass
            record_timing("model_http_attempt", None, monotonic(), status="completed")
            snapshots["parent"] = timing_snapshot("parent")
            snapshots["parent"][0]["status"] = "changed snapshot"
            assert timing_snapshot("parent")[0]["status"] == "completed"
            # 普通子任务继承可变收集器，归档事务在线程中也能读取同一份安全快照。
            inherited = await asyncio.to_thread(timing_snapshot, "parent")
            assert inherited == timing_snapshot("parent")
        finally:
            release.set()
            await task
    record_timing("model_http_attempt", None, monotonic(), status="completed")
    fields = [record.llm_timing for record in caplog.records if hasattr(record, "llm_timing")]
    assert [item["request_id"] for item in fields] == ["child", "other", "parent", None]
    assert timing_snapshot("parent") == ()
    for key in ("child", "other", "parent"):
        assert len(snapshots[key]) == 1
        assert snapshots[key][0]["request_id"] == key
        assert snapshots[key][0]["started_ms"] >= 0
