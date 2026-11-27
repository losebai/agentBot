"""配置、普通文本、媒体能力及调用记录的有界数据契约。"""

from datetime import datetime
from typing import Generic, Literal, TypeVar
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    computed_field,
    field_validator,
    model_validator,
)

from agent_bot.ai.model_reference import model_reference
from agent_bot.credential_values import CredentialSnapshot, CredentialValue
from agent_bot.models import ChatMessage, LlmRequestOptions

ProviderProtocol = Literal["openai-responses", "openai-chat", "ollama", "mossapi"]
CallStatus = Literal["completed", "failed", "cancelled"]
T = TypeVar("T")


class AiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)


class ModelMediaCapabilities(AiModel):
    """管理员明确声明的媒体能力，不通过模型名称推断。"""

    vision_enabled: bool = False
    image_api_profile: Literal["none", "gpt-image", "legacy-b64", "moss-url"] = "none"
    audio_chat_enabled: bool = False


class ProviderFields(AiModel):
    """供应商可公开的连接信息，不包含写入凭据。"""

    name: str = Field(min_length=1, max_length=100)
    protocol: ProviderProtocol
    base_url: str = Field(min_length=1, max_length=2048)
    user_agent: str = Field(default="", max_length=512)
    enabled: bool = False
    description: str = Field(default="", max_length=1000)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        if not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("invalid name")
        return value

    @field_validator("base_url")
    @classmethod
    def check_url(cls, value: str) -> str:
        if any(ord(char) <= 32 or ord(char) == 127 for char in value):
            raise ValueError("invalid endpoint")
        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
        ):
            raise ValueError("invalid endpoint")
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError("invalid endpoint port")
        path = parts.path.rstrip("/")
        if path.endswith(("/responses", "/chat/completions", "/api/chat")):
            raise ValueError("use API root rather than complete endpoint")
        return value.rstrip("/")

    @field_validator("user_agent")
    @classmethod
    def check_user_agent(cls, value: str) -> str:
        """自定义请求头只允许可打印 ASCII，避免非法编码和头部注入。"""
        if any(not 32 <= ord(char) <= 126 for char in value):
            raise ValueError("invalid user agent")
        return value.strip()


class ProviderCreate(ProviderFields):
    """创建供应商时直接接收密钥，不使用环境变量引用。"""

    credential: CredentialValue | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def require_remote_credential(self):
        """OpenAI 兼容协议必须鉴权，只有本地 Ollama 可以显式匿名访问。"""
        if self.protocol != "ollama" and self.credential is None:
            raise ValueError("credential is required for OpenAI-compatible providers")
        return self


class ProviderView(ProviderFields, CredentialSnapshot):
    """公开字段与不序列化的内部凭据快照分离。"""

    id: int
    revision: int
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ProviderCredential(AiModel):
    """管理员显式查看单个供应商时返回明文，不进入目录列表。"""

    credential: str = Field(min_length=1, max_length=4096, repr=False)


class ProviderUpdate(AiModel):
    """版本化修改供应商；省略凭据保留，显式 null 清除。"""

    expected_revision: int = Field(ge=1)
    name: str | None = None
    protocol: ProviderProtocol | None = None
    base_url: str | None = None
    user_agent: str | None = None
    credential: CredentialValue | None = Field(default=None, repr=False)
    enabled: bool | None = None
    description: str | None = None


class ModelCreate(AiModel):
    """以供应商和上游标识登记模型，别名仅供旧客户端兼容。"""

    alias: str | None = Field(default=None, min_length=1, max_length=200)
    upstream_model: str = Field(min_length=1, max_length=200)
    provider_id: int = Field(ge=1)
    enabled: bool = False
    media: ModelMediaCapabilities = Field(default_factory=ModelMediaCapabilities)

    @field_validator("alias", "upstream_model")
    @classmethod
    def check_text(cls, value: str | None) -> str | None:
        """禁止空名称和控制字符进入目录。"""
        if value is None:
            return None
        if not value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("invalid model name")
        return value


class ModelView(ModelCreate):
    """模型稳定身份、供应商显示名称及媒体表安装状态。"""

    # 空名称只用于旧持久快照；目录读取必须提供真实供应商名称。
    provider_name: str = ""
    provider_protocol: ProviderProtocol | None = None
    media_initialized: bool = False
    id: int = Field(ge=1)
    revision: int
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_reference_snapshot(cls, value):
        """兼容已序列化快照回读，但禁止外部引用覆盖记录身份。"""
        if isinstance(value, dict) and "reference" in value:
            supplied = value["reference"]
            id = value.get("id")
            if id is None:
                raise ValueError("model reference requires id")
            if isinstance(id, bool) or supplied != model_reference(int(id)):
                raise ValueError("model reference does not match id")
            return {key: item for key, item in value.items() if key != "reference"}
        return value

    @computed_field
    @property
    def reference(self) -> str:
        """引用只由记录 ID 派生，供应商改名不影响调用绑定。"""
        return model_reference(self.id)


class ModelUpdate(AiModel):
    """能力省略时保留，传入对象时完整替换。"""

    expected_revision: int = Field(ge=1)
    alias: str | None = None
    upstream_model: str | None = None
    provider_id: int | None = Field(default=None, ge=1)
    enabled: bool | None = None
    media: ModelMediaCapabilities | None = None

    @field_validator("media")
    @classmethod
    def reject_null_media(cls, value):
        """显式空值不可误解为清空或保留配置。"""
        if value is None:
            raise ValueError("media cannot be null")
        return value


class VersionDelete(AiModel):
    expected_revision: int = Field(ge=1)


class UpstreamModels(AiModel):
    """发现结果绑定供应商版本，禁止在切换配置后误用旧列表。"""

    provider_id: int
    revision: int
    models: tuple[str, ...]


class ModelImportItem(AiModel):
    """准确上游标识及仅为旧客户端保留的可空别名。"""

    alias: str | None = None
    upstream_model: str

    @model_validator(mode="after")
    def validate_names(self):
        """复用手动登记的名称约束，不根据名称推断能力。"""
        ModelCreate(alias=self.alias, upstream_model=self.upstream_model, provider_id=1)
        return self


class ModelImportRequest(AiModel):
    """一批模型共用供应商版本；同步可显式要求报告并跳过别名冲突。"""

    expected_revision: int = Field(ge=1)
    skip_alias_conflicts: bool = False
    models: tuple[ModelImportItem, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_names(self):
        """批内上游标识及显式旧别名重复直接拒绝，空别名可重复。"""
        for field in ("alias", "upstream_model"):
            names = [
                getattr(item, field) for item in self.models if getattr(item, field) is not None
            ]
            if len(set(names)) != len(names):
                raise ValueError("duplicate import model")
        return self


class ModelImportResult(AiModel):
    """区分新登记、同供应商已登记及旧客户端显式别名冲突。"""

    provider_id: int
    revision: int
    imported: tuple[ModelView, ...]
    skipped: tuple[str, ...]
    conflicts: tuple[ModelImportItem, ...] = ()


class Page(AiModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = None


class CatalogPage(Page[T], Generic[T]):
    """模型目录页额外返回筛选后的总数，供管理页面直接按页码跳转。"""

    total: int = Field(ge=0)


class ResolvedModel(AiModel):
    model: ModelView
    provider: ProviderView


class CatalogReadiness(AiModel):
    initialized: bool
    model_available: bool = False
    provider_available: bool = False
    credential_available: bool = False
    code: str | None = None


class TextRequest(AiModel):
    """文本请求保留结构与单条限制，历史容量由服务端上下文预算控制。"""

    model: str = Field(min_length=1, max_length=200)
    session_id: str = Field(min_length=1, max_length=256)
    request_id: str = Field(min_length=1, max_length=256)
    prompt: str = Field(min_length=1, max_length=32000)
    messages: tuple[ChatMessage, ...] = ()
    image_data: bytes | None = Field(default=None, max_length=2 * 1024 * 1024,
                                     repr=False, exclude=True)
    image_mime_type: Literal["image/png", "image/jpeg", "image/webp"] | None = None
    options: LlmRequestOptions = Field(default_factory=LlmRequestOptions)
    timeout_seconds: float = Field(default=300, gt=0, le=300, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_messages(self):
        """校验消息结构和单条长度；总上下文预算由服务端运行配置决定。"""
        if (self.image_data is None) != (self.image_mime_type is None):
            raise ValueError("incomplete image input")
        messages = self.messages or (ChatMessage(role="user", content=self.prompt),)
        if not self.prompt.strip() or not self.model.strip():
            raise ValueError("empty text")
        if (
            messages[-1].role != "user"
            or not messages[-1].content.strip()
            or any(len(item.content) > 32000 for item in messages)
        ):
            raise ValueError("invalid text conversation")
        object.__setattr__(self, "messages", messages)
        return self


class ProviderCall(AiModel):
    request: TextRequest
    resolved: ResolvedModel
    credential: SecretStr | None = Field(default=None, repr=False, exclude=True)


class TokenUsage(AiModel):
    """模型上报的输入、输出和缓存输入用量；未上报字段保留未知值。"""

    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    cached_tokens: int | None = Field(default=None, ge=0)
    cache_prompt_tokens: int | None = Field(default=None, ge=0)

    def add(self, other: "TokenUsage") -> "TokenUsage":
        """累计 Agent 轮次；普通用量保持未知语义，缓存只累计具有有效输入分母的样本。"""
        values = {
            field: getattr(self, field) + getattr(other, field)
            if getattr(self, field) is not None and getattr(other, field) is not None else None
            for field in ("prompt_tokens", "completion_tokens", "total_tokens")
        }
        samples = [
            (usage.cached_tokens, usage.cache_prompt_tokens
             if usage.cache_prompt_tokens is not None else usage.prompt_tokens)
            for usage in (self, other)
        ]
        samples = [(cached, prompt) for cached, prompt in samples
                   if cached is not None and prompt is not None]
        return TokenUsage(
            **values,
            cached_tokens=sum(cached for cached, _ in samples) if samples else None,
            cache_prompt_tokens=sum(prompt for _, prompt in samples) if samples else None,
        )


class ProviderResult(AiModel):
    """非流式模型结果，供应商 JSON 仅供归档。"""

    content: str
    model: str
    finish_reason: str = "stop"
    usage: TokenUsage = Field(default_factory=TokenUsage)
    llm_response: dict | list[dict] | None = Field(default=None, exclude=True, repr=False)


class ProviderDelta(AiModel):
    """流式模型事件，供应商 JSON 仅随已校验的终态传递。"""

    kind: Literal["content", "done"]
    content: str = ""
    model: str | None = None
    finish_reason: str = "stop"
    usage: TokenUsage = Field(default_factory=TokenUsage)
    llm_response: dict | list[dict] | None = Field(default=None, exclude=True, repr=False)


class CompletionMetadata(AiModel):
    execution_id: str
    request_id: str
    model: str
    finish_reason: str
    usage: TokenUsage
    duration_ms: int
    record_saved: bool


class AiCompletion(CompletionMetadata):
    content: str

    def metadata(self) -> CompletionMetadata:
        return CompletionMetadata.model_validate(self.model_dump(exclude={"content"}))


class AiEvent(AiModel):
    kind: Literal["start", "delta", "done", "error"]
    request_id: str
    delta: str | None = None
    metadata: CompletionMetadata | None = None
    code: str | None = None
    message: str | None = None


class SessionSummary(AiModel):
    execution_id: str
    session_id: str
    request_id: str
    configured_model: str
    model: str
    status: CallStatus
    duration_ms: int
    usage: TokenUsage
    created_at: datetime
    error_code: str | None = None


class SessionDetail(SessionSummary):
    prompt: str
    content: str


class SessionWrite(SessionDetail):
    """普通调用写入统一归档；请求快照和上游响应不进入旧版执行详情。"""

    request_context: dict | None = None
    llm_response: dict | list[dict] | None = Field(default=None, repr=False)
