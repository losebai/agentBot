"""DSH 双向调用的严格、只读 MVP 协议。"""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

DshOperation = Literal["status", "read", "search", "tree"]


class DshCallContext(BaseModel):
    """传播调用链边界；身份和工作区不能由模型在工具参数中伪造。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    request_id: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    parent_request_id: str | None = Field(default=None, max_length=128)
    caller: Literal["agentbot", "dsh"]
    session_id: str | None = Field(default=None, max_length=128)
    workspace_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
    depth: int = Field(default=0, ge=0, le=8)
    deadline: AwareDatetime


class DshCallRequest(BaseModel):
    """只读操作请求；不存在 write、command 或任意路径执行字段。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    context: DshCallContext
    operation: DshOperation
    input: dict[str, str | int | bool | None] = Field(default_factory=dict, max_length=12)


class DshError(BaseModel):
    """仅允许稳定错误码和脱敏消息回传。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9_]+$")
    message: str = Field(min_length=1, max_length=500)


class DshCallResponse(BaseModel):
    """桥接服务的有界响应，未知执行结果不能被当成成功。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    request_id: str
    status: Literal["accepted", "running", "completed", "failed", "cancelled"]
    result: object | None = None
    error: DshError | None = None
