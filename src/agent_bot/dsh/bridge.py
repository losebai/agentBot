"""DSH Bridge 的出站协议适配；暂不执行文件写入或终端命令。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Protocol

from agent_bot.dsh.audit import DshAudit
from agent_bot.dsh.contracts import DshCallContext, DshCallRequest, DshCallResponse, DshError
from agent_bot.dsh.loop_guard import DshLoopGuard

READ_ONLY_OPERATIONS = frozenset({"status", "read", "search", "tree"})


class DshBridge(Protocol):
    """外部 DSH 插件或 MCP 适配器必须实现的最小请求接口。"""

    async def call(self, request: DshCallRequest) -> DshCallResponse:
        """以已配置的适配器完成一次出站请求。"""
        ...


class DshGateway:
    """在 agentBot 侧执行白名单和调用链检查，再转发至 DSH。"""

    def __init__(
        self,
        bridge: DshBridge,
        *,
        guard: DshLoopGuard | None = None,
        audit: DshAudit | None = None,
    ) -> None:
        """同一网关持有并发预算和审计写入方。"""
        self.bridge = bridge
        self.guard = guard or DshLoopGuard()
        self.audit = audit or DshAudit()

    async def call(self, request: DshCallRequest) -> DshCallResponse:
        """只允许读、搜索、目录和状态；测试不是只读操作。"""
        if request.operation not in READ_ONLY_OPERATIONS:
            return DshCallResponse(
                request_id=request.context.request_id,
                status="failed",
                error=DshError(code="DSH_OPERATION_FORBIDDEN", message="当前仅允许只读操作"),
            )
        async with self.guard.lease(request.context):
            return await self.audit.call(self.bridge, request)


def new_context(
    request_id: str, workspace_id: str, session_id: str | None = None,
) -> DshCallContext:
    """为 bot 发起的第一层请求创建可审计上下文。"""

    return DshCallContext(
        request_id=request_id,
        caller="agentbot",
        workspace_id=workspace_id,
        session_id=session_id,
        deadline=datetime.now(timezone.utc) + timedelta(seconds=120),
    )
