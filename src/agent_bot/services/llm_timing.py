"""以固定安全字段记录 LLM 链路耗时，不接受正文、地址或凭据负载。"""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from nonebot.log import LoguruHandler

logger = logging.getLogger(__name__)
# 应用默认只桥接 Uvicorn 日志；独立接入当前指标，避免 INFO 在根日志级别被丢弃。
logger.setLevel(logging.INFO)
logger.addHandler(LoguruHandler())
_request_id: ContextVar[str | None] = ContextVar("llm_timing_request_id", default=None)


@contextmanager
def timing_scope(request_id: str) -> Iterator[None]:
    """传输层继承当前执行标识；嵌套工具模型与并发请求退出时恢复各自作用域。"""
    token = _request_id.set(request_id)
    try:
        yield
    finally:
        _request_id.reset(token)


def record_timing(
    stage: str,
    request_id: str | None,
    started_monotonic: float,
    *,
    status: str,
    model: str | None = None,
    turn: int | None = None,
    first_text_ms: float | None = None,
    reused: bool | None = None,
    operation: str | None = None,
    attempt: int | None = None,
    http_status: int | None = None,
    error_type: str | None = None,
) -> None:
    """关联执行阶段及 HTTP 重试，仅记录状态码和异常类型，不读取上游正文。"""
    fields = {
        "stage": stage,
        "request_id": request_id if request_id is not None else _request_id.get(),
        "duration_ms": (monotonic() - started_monotonic) * 1000,
        "status": status,
    }
    fields.update({name: value for name, value in {
        "model": model, "turn": turn, "first_text_ms": first_text_ms,
        "reused": reused, "operation": operation,
        "attempt": attempt, "http_status": http_status, "error_type": error_type,
    }.items() if value is not None})
    # 文本日志也输出 JSON，未启用结构化格式器时仍可观察；extra 便于日志采集与测试。
    logger.info("llm_timing %s", json.dumps(fields, ensure_ascii=False),
                extra={"llm_timing": fields})
