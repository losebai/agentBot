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
_TimingFields = dict[str, str | int | float | bool | None]
_trace: ContextVar[tuple[float, list[_TimingFields]] | None] = ContextVar(
    "llm_timing_trace", default=None,
)


@contextmanager
def timing_scope(request_id: str) -> Iterator[None]:
    """收集本次执行的安全计时；子任务共享，嵌套模型和并发请求分别隔离。"""
    token = _request_id.set(request_id)
    trace_token = _trace.set((monotonic(), []))
    try:
        yield
    finally:
        _trace.reset(trace_token)
        _request_id.reset(token)


def timing_snapshot(execution_id: str) -> tuple[_TimingFields, ...]:
    """归档只取匹配执行的快照，不写入父请求或其他并发调用的计时。"""
    trace = _trace.get()
    if trace is None or _request_id.get() != execution_id:
        return ()
    return tuple(dict(item) for item in trace[1])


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
    trace = _trace.get()
    if trace is not None and fields["request_id"] == _request_id.get():
        # 起点偏移与阶段耗时一并保存，重叠阶段不能直接相加；不增加数据库写入。
        trace[1].append({**fields, "started_ms": (started_monotonic - trace[0]) * 1000})
    # 文本日志也输出 JSON，未启用结构化格式器时仍可观察；extra 便于日志采集与测试。
    logger.info("llm_timing %s", json.dumps(fields, ensure_ascii=False),
                extra={"llm_timing": fields})
