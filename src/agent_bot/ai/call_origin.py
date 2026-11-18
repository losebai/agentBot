"""通过任务局部上下文标记指令、自动发言及自主循环，保持普通模型协议不变。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

command_call: ContextVar[bool] = ContextVar("command_call", default=False)
auto_speak_call: ContextVar[bool] = ContextVar("auto_speak_call", default=False)
autonomy_call: ContextVar[bool] = ContextVar("autonomy_call", default=False)
automatic_decision_action: ContextVar[str | None] = ContextVar(
    "automatic_decision_action", default=None,
)
failure_parent_request: ContextVar[str | None] = ContextVar("failure_parent_request", default=None)
reply_review_request: ContextVar[str | None] = ContextVar("reply_review_request", default=None)


@asynccontextmanager
async def failure_explanation_scope(request_id: str) -> AsyncIterator[None]:
    """失败说明保留父请求关系，并发调用和异常退出后恢复原标记。"""
    token = failure_parent_request.set(request_id)
    try:
        yield
    finally:
        failure_parent_request.reset(token)


@asynccontextmanager
async def automatic_decision_scope(action: str) -> AsyncIterator[None]:
    """统一判断使用独立系统调用标记，隔离业务人设与普通对话统计。"""
    token = automatic_decision_action.set(action)
    try:
        yield
    finally:
        automatic_decision_action.reset(token)


@asynccontextmanager
async def autonomy_scope(*, enabled: bool = True) -> AsyncIterator[None]:
    """后台步骤归入系统调用，直接对话不带此标记；退出和取消后恢复来源。"""
    token = autonomy_call.set(enabled)
    try:
        yield
    finally:
        autonomy_call.reset(token)


@asynccontextmanager
async def auto_speak_scope() -> AsyncIterator[None]:
    """独立模型的单次群聊决策使用系统分类，退出或取消时恢复标记。"""
    token = auto_speak_call.set(True)
    try:
        yield
    finally:
        auto_speak_call.reset(token)


@asynccontextmanager
async def command_scope() -> AsyncIterator[None]:
    """指令内创建的模型任务继承标记，退出或取消后恢复调用方的上下文。"""
    token = command_call.set(True)
    try:
        yield
    finally:
        command_call.reset(token)
