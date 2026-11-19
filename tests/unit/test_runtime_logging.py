"""运行日志轮转与同一天重启后的追加行为。"""

from datetime import date
from time import monotonic

from nonebot import logger

from agent_bot import runtime_logging
from agent_bot.services.chat_timing import chat_timing_scope, record_chat_timing


def test_daily_log_appends_timing_after_restart(tmp_path, monkeypatch):
    """普通服务重启后仍写到当日文件，并保留同一业务请求的时序行。"""
    monkeypatch.setattr(runtime_logging, "_sink_id", None)
    path = tmp_path / "logs" / f"taobot-{date.today():%Y-%m-%d}.log"
    try:
        runtime_logging.configure_daily_log(tmp_path)
        first_sink = runtime_logging._sink_id
        with chat_timing_scope("qq-first"):
            record_chat_timing("queue_generate", monotonic())
        logger.complete()
        logger.remove(first_sink)

        monkeypatch.setattr(runtime_logging, "_sink_id", None)
        runtime_logging.configure_daily_log(tmp_path)
        with chat_timing_scope("qq-second"):
            record_chat_timing("queue_deliver", monotonic())
        logger.complete()

        content = path.read_text(encoding="utf-8")
        assert '"request_id": "qq-first"' in content
        assert '"request_id": "qq-second"' in content
    finally:
        if runtime_logging._sink_id is not None:
            logger.remove(runtime_logging._sink_id)
        runtime_logging._sink_id = None
