"""副作用工具跨重试保存的类型化执行结果。"""

from __future__ import annotations

from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

EffectToolName = Literal[
    "job_result",
    "file_send",
    "outgoing_message",
    "image_generate",
    "audio_generate",
    "send_reply",
    "mention_member",
    "local_workflow_generate_image",
    "local_workflow_generate_video",
    "tts_generate",
    "image_start_reply",
    "image_completion_reply",
]


class DeliveryEffect(BaseModel):
    """平台已经确认的发送回执；上下文库恢复时只补记日志，不重新发送。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["delivery"] = "delivery"
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")
    message_id: str | None = Field(default=None, max_length=128)


class FileEffect(BaseModel):
    """已上传到当前会话的文件回执，不保存原件字节、路径或可修改的接收人。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["file"] = "file"
    material_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    name: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=20 * 1024 * 1024)
    record_warning: bool = False


MAX_REPLY_EFFECT_CHARS = 32_000


class ReplyEffect(BaseModel):
    """模型选定、由会话队列统一投递的一条最终回复。"""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)
    kind: Literal["reply"] = "reply"
    text: str = Field(min_length=1, max_length=MAX_REPLY_EFFECT_CHARS)
    target_user_id: int | None = Field(default=None, gt=0)


class MentionEffect(BaseModel):
    """平台已经接收的群提醒结果。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["mention"] = "mention"
    message_id: int | str | None = None
    target_user_id: int = Field(gt=0)


class ImageEffect(BaseModel):
    """经过工具校验、待恢复到收集器的图片。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["image"] = "image"
    workflow_key: str = Field(min_length=1, max_length=128)
    media_type: Literal["image/png", "image/jpeg", "image/webp", "image/gif"]
    data: str = Field(min_length=1, max_length=13_981_016, repr=False)


class VideoEffect(BaseModel):
    """视频回执仅保存媒体 ID，文件读取必须重新验证任务会话归属。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["video"] = "video"
    workflow_key: str = Field(min_length=1, max_length=128)
    asset_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class ImageTaskEffect(BaseModel):
    """已持久化提交的后台绘图任务，不表示图片已经生成。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["image_task"] = "image_task"
    task_id: str = Field(min_length=1, max_length=128)


class JobResultEffect(BaseModel):
    """定时 Agent 已完成的投递结果，保留媒体及提醒元数据供 QQ 队列直接恢复。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["job_result"] = "job_result"
    content: str = Field(min_length=1, max_length=64000)
    delivery: dict[str, object]

    @model_validator(mode="after")
    def validate_delivery(self) -> JobResultEffect:
        """沿用队列的媒体与正文约束，延迟导入避免聊天服务装配循环依赖。"""
        from agent_bot.services.conversation_queue import ConversationResult

        ConversationResult.model_validate(self.delivery)
        return self


class SpeechEffect(BaseModel):
    """独立于本地文件寿命保存的已生成 WAV。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["speech"] = "speech"
    text: str = Field(min_length=1, max_length=4096, repr=False)
    data: str = Field(min_length=1, max_length=13_981_016, repr=False)


ToolEffect = Annotated[
    FileEffect
    | ReplyEffect
    | MentionEffect
    | ImageEffect
    | VideoEffect
    | ImageTaskEffect
    | SpeechEffect
    | DeliveryEffect
    | JobResultEffect,
    Field(discriminator="kind"),
]


class ToolOperation(BaseModel):
    """执行权和结果一同保存；RUNNING 不允许另一个调用重新执行。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["RUNNING", "COMPLETED"] = "RUNNING"
    result: ToolEffect | None = None

    @model_validator(mode="after")
    def validate_result(self) -> ToolOperation:
        """完成态必须有结果，执行态不得携带结果。"""

        if (self.status == "COMPLETED") != (self.result is not None):
            raise ValueError("tool operation state is invalid")
        return self


class ToolOperationConflict(RuntimeError):
    """操作正在执行、结果不明，或重试尝试改变已占用操作的参数。"""


class ToolOperationStore(Protocol):
    """副作用执行前占位、执行后保存和重试恢复的持久端口。"""

    async def begin(
        self, job_id: str, tool: EffectToolName, signature: str,
    ) -> ToolEffect | None: ...

    async def resume_video(self, job_id: str, signature: str) -> VideoEffect | None:
        """仅在上游 ID 已持久化后读取相同请求的执行权或完成回执。"""
        ...

    async def complete(
        self, job_id: str, tool: EffectToolName, signature: str, result: ToolEffect,
    ) -> None: ...

    async def completed(self, job_id: str, tool: EffectToolName) -> ToolEffect | None: ...
