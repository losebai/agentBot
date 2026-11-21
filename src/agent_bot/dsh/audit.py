"""DSH 调用的最小脱敏审计接口，实际存储由宿主注入。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from inspect import isawaitable
from time import monotonic

from agent_bot.dsh.contracts import DshCallRequest, DshCallResponse

logger = logging.getLogger(__name__)


def _log_record(record: dict[str, object]) -> None:
    """审计字段固定，不保留查询、原始响应、凭据或会话原文。"""
    logger.info("DSH bridge call: %s", record)


class DshAudit:
    """只记录元数据，不记录令牌、路径正文、命令和 QQ 原文。"""

    def __init__(
        self, sink: Callable[[dict[str, object]], Awaitable[None] | None] | None = None,
    ) -> None:
        """默认使用宿主日志，测试和部署可以注入专用记录后端。"""
        self.sink = sink or _log_record

    async def _emit(self, record: dict[str, object]) -> None:
        """支持同步日志或异步审计后端。"""
        result = self.sink(record)
        if isawaitable(result):
            await result

    async def call(self, bridge, request: DshCallRequest) -> DshCallResponse:
        """记录成功或失败类别后返回原始受控响应。"""
        started = monotonic()
        try:
            response = await bridge.call(request)
        except asyncio.CancelledError:
            await self._emit(self._record(request, "cancelled", started))
            raise
        except Exception:
            await self._emit(self._record(request, "failed", started))
            raise
        await self._emit(self._record(request, response.status, started))
        return response

    def _record(self, request: DshCallRequest, status: str, started: float) -> dict[str, object]:
        return {
            "request_id": request.context.request_id,
            "parent_request_id": request.context.parent_request_id,
            "caller": request.context.caller,
            "workspace_id": request.context.workspace_id,
            "operation": request.operation,
            "status": status,
            "duration_ms": round((monotonic() - started) * 1000),
        }
