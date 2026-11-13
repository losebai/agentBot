"""按业务请求标识记录模型之外的排队、存储及平台发送耗时。"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from nonebot.log import LoguruHandler

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.addHandler(LoguruHandler())
_request_id: ContextVar[str | None] = ContextVar("chat_timing_request_id", default=None)


@contextmanager
def chat_timing_scope(request_id: str | None) -> Iterator[None]:
    """绑定 QQ 业务标识；线程继承此身份，模型的执行标识不会覆盖它。"""
    token = _request_id.set(request_id)
    try:
        yield
    finally:
        _request_id.reset(token)


def record_chat_timing(
    stage: str, started_monotonic: float, *, status: str = "completed",
    operation: str | None = None, error_type: str | None = None,
) -> None:
    """只输出固定计时字段，不接受 SQL、正文、目标账号或数据库凭据。"""
    request_id = _request_id.get()
    if request_id is None:
        return
    fields = {
        "stage": stage, "request_id": request_id,
        "duration_ms": (monotonic() - started_monotonic) * 1000, "status": status,
    }
    fields.update({key: value for key, value in {
        "operation": operation, "error_type": error_type,
    }.items() if value is not None})
    logger.info("chat_timing %s", json.dumps(fields, ensure_ascii=False),
                extra={"chat_timing": fields})


@contextmanager
def chat_stage(stage: str, *, operation: str | None = None) -> Iterator[None]:
    """覆盖 await 与同步事务阶段，异常及取消原样传播，不发起重试。"""
    started = monotonic()
    status, error_type = "completed", None
    try:
        yield
    except BaseException as error:
        status = "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
        error_type = type(error).__name__
        raise
    finally:
        record_chat_timing(stage, started, status=status, operation=operation,
                           error_type=error_type)
