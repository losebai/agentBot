"""限制 DSH 双向调用的递归深度、截止时间和并发数量。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from agent_bot.dsh.contracts import DshCallContext


class DshCallLimitError(RuntimeError):
    """调用上下文违反 DSH 集成的安全边界。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class DshLoopGuard:
    """只负责调用链边界，不执行文件、终端或模型操作。"""

    def __init__(self, *, max_depth: int = 2, max_active: int = 2) -> None:
        self.max_depth = max_depth
        self._slots = asyncio.Semaphore(max_active)

    def validate(self, context: DshCallContext) -> None:
        """拒绝过深或过期的调用，防止 bot 与 DSH 无限互相触发。"""
        if context.depth > self.max_depth:
            raise DshCallLimitError("DSH_CALL_DEPTH", "DSH 调用链超过允许深度")
        if context.parent_request_id == context.request_id:
            raise DshCallLimitError("DSH_CALL_REPLAY", "DSH 请求不能引用自身")
        if context.caller == "dsh" and context.parent_request_id is None:
            raise DshCallLimitError("DSH_CALL_PARENT", "DSH 转发请求缺少父调用")
        if context.deadline <= datetime.now(timezone.utc):
            raise DshCallLimitError("DSH_CALL_DEADLINE", "DSH 请求已超过截止时间")

    @asynccontextmanager
    async def lease(self, context: DshCallContext) -> AsyncIterator[None]:
        """繁忙时立即拒绝；正常退出、失败和取消都会归还槽位。"""
        self.validate(context)
        if self._slots.locked():
            raise DshCallLimitError("DSH_CALL_BUSY", "DSH 集成当前调用繁忙")
        await self._slots.acquire()
        try:
            yield
        finally:
            self._slots.release()
