"""NoneBot 插件配置。"""

import json
import re
import unicodedata
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address
from typing import Literal
from urllib.parse import urlsplit

from nonebot.adapters.onebot.utils import WSUrl
from pydantic import (
    AnyHttpUrl,
    AnyUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.networks import IPvAnyAddress

from agent_bot.ai.context import DEFAULT_CONTEXT_MAX_CHARS
from agent_bot.keyword_reply import (
    MAX_KEYWORD_CHARS,
    MAX_KEYWORD_REPLY_CHARS,
    MAX_KEYWORD_RULES,
    contains_disallowed_control,
    normalize_keyword,
)
from agent_bot.memory.cron import parse_memory_cron
from agent_bot.memory.promotion import DEFAULT_PROMOTION_POLICY, PromotionPolicy
from agent_bot.models import REASONING_EFFORTS
from agent_bot.onebot_config import OneBotAccountConnection, validate_account_connections
from agent_bot.services.multi_reply import DEFAULT_MULTI_REPLY_PROMPT

_MCP_SERVICE_CODE = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}")


def in_active_time_range(value: str, now: datetime) -> bool:
    """按北京时间判断已校验的每日时段，包含开始、排除结束，空值表示全天。"""
    if not value:
        return True
    start, end = value.split("-")
    current = now.astimezone(timezone(timedelta(hours=8))).strftime("%H:%M")
    if start < end:
        return start <= current < end
    return current >= start or current < end


class PluginConfig(BaseModel):
    """从 NoneBot 全局配置中读取的 chat 配置。"""

    model_config = ConfigDict(
        extra="ignore",
        hide_input_in_errors=True,
        str_strip_whitespace=True,
    )

    chat_python_agent_code: str | None = Field(
        default=None, pattern=r"^[a-z][a-z0-9_-]{0,63}$"
    )
    chat_system_prompt: str = Field(
        default="请直接、友好地回应用户。",
        max_length=20_000,
        repr=False,
    )
    chat_llm_max_tokens: int | None = Field(default=None, ge=1, le=128_000)
    # 输入上下文预算独立于输出 Token 上限，修改后由运行快照热刷新生效。
    chat_llm_context_max_chars: int = Field(default=DEFAULT_CONTEXT_MAX_CHARS, gt=0)
    # 默认接近预算上限时再批量压缩，减少历史前缀变化；显式保存的比例仍优先。
    chat_llm_context_compression_threshold_percent: float = Field(
        default=95, gt=0, le=100, allow_inf_nan=False,
    )
    chat_llm_temperature: float | None = Field(
        default=None,
        ge=0,
        le=2,
        allow_inf_nan=False,
    )
    chat_llm_top_p: float | None = Field(
        default=None,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )
    chat_llm_top_k: int | None = Field(default=None, ge=1, le=100)
    chat_llm_min_p: float | None = Field(
        default=None,
        ge=0,
        le=1,
        allow_inf_nan=False,
    )
    chat_llm_presence_penalty: float | None = Field(
        default=None,
        ge=-2,
        le=2,
        allow_inf_nan=False,
    )
    chat_llm_frequency_penalty: float | None = Field(
        default=None,
        ge=-2,
        le=2,
        allow_inf_nan=False,
    )
    chat_llm_repetition_penalty: float | None = Field(
        default=None,
        ge=1,
        le=2,
        allow_inf_nan=False,
    )
    chat_llm_stop: list[str] | None = None
    # 空值沿用供应商默认策略；none 用于显式关闭，其他值控制推理预算。
    chat_llm_reasoning_effort: str | None = None
    chat_llm_forward_user_name: bool = False
    # 默认五次，可由设置任意调整；空值不限制次数，普通聊天与联网共用预算。
    chat_agent_max_steps: int | None = Field(default=5, ge=1)
    # 仅保存本项目已登记的通用 MCP 服务 code，不接受端点或凭据。
    chat_mcp_services: list[str] = Field(default_factory=list, max_length=3)
    # 仅控制 Agent 是否挂载受限联网搜索工具。
    chat_web_search_enabled: bool = True
    # 历史配置兼容字段，不再作为联网工具的独立预算。
    chat_web_search_max_steps: int = Field(default=3, ge=1)
    chat_image_recognition_enabled: bool = True
    chat_max_images_per_message: int = Field(default=4, ge=1, le=8)
    chat_image_generation_enabled: bool = False
    chat_image_timeout_seconds: float = Field(
        default=60,
        ge=1,
        le=120,
        allow_inf_nan=False,
    )
    chat_image_response_format: Literal["png", "jpeg", "webp"] = "png"
    chat_image_max_bytes: int = Field(
        default=10_485_760,
        ge=1024,
        le=10_485_760,
    )
    chat_local_workflow_enabled: bool = False
    chat_local_workflow_base_url: str = "http://127.0.0.1:8188"
    chat_local_workflow_directory: str | None = Field(
        default=None,
        min_length=1,
        max_length=1024,
    )
    chat_local_workflow_default_key: str = Field(
        default="sdxl-lightning-4step",
        min_length=1,
        max_length=128,
        pattern=r"^[a-z0-9][a-z0-9-]{0,127}$",
    )
    chat_local_workflow_timeout_seconds: float = Field(
        default=500,
        ge=10,
        le=3600,
        allow_inf_nan=False,
    )
    chat_keyword_at_replies: dict[str, str] = Field(
        default_factory=dict,
        repr=False,
    )
    chat_auto_mention_enabled: bool = True
    chat_mention_tool_enabled: bool = True
    chat_tts_enabled: bool = False
    chat_tts_url: str | None = Field(default=None, max_length=2048)
    chat_tts_token: SecretStr | None = Field(default=None, repr=False)
    chat_tts_model: str = Field(default="tts-1", min_length=1, max_length=255)
    chat_tts_voice: str = Field(default="alloy", min_length=1, max_length=255)
    chat_tts_response_format: Literal["mp3", "opus", "aac", "flac", "wav", "pcm"] = "mp3"
    chat_tts_speed: float = Field(default=1, ge=0.25, le=4, allow_inf_nan=False)
    chat_tts_timeout_seconds: float = Field(
        default=30,
        ge=1,
        le=120,
        allow_inf_nan=False,
    )
    chat_tts_max_input_chars: int = Field(default=1000, ge=1, le=4096)
    chat_tts_max_audio_bytes: int = Field(
        default=5_242_880,
        ge=1024,
        le=10_485_760,
    )
    chat_tts_reference_audio_path: str | None = Field(
        default=None,
        min_length=1,
        max_length=2048,
    )
    chat_tts_reference_text: str | None = Field(
        default=None,
        min_length=1,
        max_length=4000,
        repr=False,
    )
    chat_tts_reference_language: Literal["zh", "en", "ja", "yue", "ko"] = "zh"
    chat_tts_text_language: Literal["zh", "en", "ja", "yue", "ko"] = "zh"
    chat_tts_output_directory: str = Field(
        default="data/tts",
        min_length=1,
        max_length=1024,
    )
    chat_mcp_enabled: bool = False
    chat_mcp_mount_path: str = "/mcp"
    chat_mcp_allowed_hosts: list[str] = Field(
        default_factory=lambda: ["127.0.0.1:*", "localhost:*", "chat:*"],
        min_length=1,
        max_length=20,
    )
    chat_mcp_session_ttl_seconds: float = Field(default=120, ge=1, le=300)
    chat_mcp_max_sessions: int = Field(default=1000, ge=1, le=10_000)
    # Job 由本地 Python 执行，通过请求令牌绑定原 QQ 身份。
    chat_job_enabled: bool = False
    chat_job_poll_seconds: float = Field(default=5, ge=1, le=60, allow_inf_nan=False)
    chat_active_actions_paused: bool = False
    chat_autonomy_capture_enabled: bool = False
    # 总决策不替代各功能开关、访问策略与来源证据校验。
    chat_auto_decision_enabled: bool = False
    chat_auto_decision_mood_enabled: bool = True
    chat_auto_decision_person_profile_enabled: bool = True
    chat_auto_decision_memory_trigger_mode: Literal['message', 'cron'] = 'message'
    chat_auto_decision_memory_cron: str = Field(default='', max_length=128, validate_default=True)
    # 独立授权后台审核记忆漏斗送审的群聊话题。
    chat_auto_decision_knowledge_enabled: bool = False
    chat_auto_decision_memory_buffer_enabled: bool = False
    chat_memory_buffer_promotion: PromotionPolicy = DEFAULT_PROMOTION_POLICY
    chat_memory_hindsight_url: str | None = Field(default=None, max_length=2048)
    chat_memory_hindsight_bank: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$",
    )
    chat_memory_hindsight_api_key: SecretStr | None = None
    chat_auto_decision_model: str = Field(default="", max_length=200)
    chat_auto_decision_timeout_seconds: float = Field(default=30, gt=0, le=300)
    # 决策端点和凭据只从管理端 MCP 目录读取，配置中只保存 code。
    # 两种主动行为分别限制每日生效时间；空字符串明确表示全天。
    chat_greeting_time_range: str = Field(default="", max_length=11)
    chat_auto_speak_time_range: str = Field(default="", max_length=11)
    chat_auto_speak_enabled: bool = False
    chat_auto_speak_decision_backend: Literal["laya", "llm"] = "laya"
    chat_auto_speak_decision_model: str = Field(default="", max_length=200)
    chat_auto_speak_llm_prompt: str = Field(
        default=("判断现在是否适合主动发言。仅当发言自然、有明确价值且不会打扰群聊时"
                 "选择 speak，否则选择 silent。"),
        min_length=1, max_length=1000, repr=False,
    )
    chat_auto_speak_mcp_code: str | None = Field(
        default=None, pattern=r"^[a-z][a-z0-9_-]{0,63}$"
    )
    chat_auto_speak_bot_id: SecretStr | None = Field(default=None, repr=False)
    chat_auto_speak_groups: set[str] | str | int = Field(default_factory=set, repr=False)
    chat_auto_speak_trigger_mode: Literal["interval", "message"] = "interval"
    chat_auto_speak_prompt: str = Field(
        default="", max_length=1000, repr=False,
    )
    chat_auto_speak_laya_prompt: str = Field(
        default=("结合自动发言会话历史和当前群聊，判断现在是否适合主动发言；"
                 "仅当发言自然、有明确价值且不会打扰群聊时选择 speak，否则选择 silent。"),
        min_length=1, max_length=1000, repr=False,
    )
    chat_auto_speak_initial_delay_seconds: float = Field(
        default=60, ge=10, le=86400, allow_inf_nan=False,
    )
    chat_auto_speak_interval_seconds: float = Field(
        default=3600, gt=0, le=2592000, allow_inf_nan=False,
    )
    chat_auto_speak_message_interval_seconds: float = Field(
        default=0, ge=0, le=2592000, allow_inf_nan=False,
    )
    chat_auto_speak_max_reply_chars: int = Field(default=500, ge=1, le=1000)
    # 私聊与群聊主动问候独立于群聊自动发言，目标均通过普通会话队列投递。
    chat_greeting_frequency: Literal["off", "low", "medium", "high"] = "off"
    chat_greeting_bot_id: SecretStr | None = Field(default=None, repr=False)
    chat_greeting_owner_id: str | None = Field(
        default=None, pattern=r"^[1-9][0-9]{4,19}$",
    )
    chat_greeting_prompt: str = Field(
        default="请自然地向主人主动问候，简短表达关心并开启轻松对话。",
        min_length=1, max_length=2000, repr=False,
    )
    chat_greeting_groups: set[str] = Field(default_factory=set, repr=False)
    onebot_v11_access_token: SecretStr = Field(repr=False)
    # 旧凭据映射只保留迁移读取；新账号以完整连接记录绑定地址和密钥。
    onebot_v11_account_tokens: dict[str, SecretStr] = Field(default_factory=dict, repr=False)
    onebot_v11_accounts: dict[str, OneBotAccountConnection] = Field(
        default_factory=dict, repr=False,
    )
    chat_session_secret: SecretStr = Field(repr=False)
    chat_naraka_cookie: SecretStr | None = Field(default=None, repr=False)
    chat_naraka_heybox_id: SecretStr | None = Field(default=None, repr=False)
    chat_naraka_default_role_id: SecretStr | None = Field(
        default=None,
        repr=False,
    )
    chat_naraka_server: str = "163"
    chat_naraka_season: str = "qianji"
    chat_naraka_battle_tid: str = "5000001"


    chat_timeout_seconds: float = Field(default=300, gt=0)
    chat_max_input_chars: int = Field(default=2000, gt=0)
    chat_history_turns: int = Field(default=6, ge=0)
    chat_history_max_chars: int = Field(default=12000, gt=0)
    chat_group_recent_context_enabled: bool = False
    chat_group_recent_context_messages: int = Field(default=10, ge=1)
    chat_group_recent_context_max_chars: int = Field(
        default=4000,
        ge=256,
        le=12000,
    )
    chat_group_recent_context_ttl_seconds: float = Field(
        default=604_800,
        ge=10,
    )
    chat_memory_enabled: bool = True
    # 百分比触发独立于摘要生成；缺少新键的旧快照由兼容校验沿用原总开关。
    chat_memory_compression_enabled: bool = True
    # 语义召回须显式选择数据库目录模型；留空时仍允许标签检索。
    chat_memory_embedding_model: str = Field(default="", max_length=200)
    chat_tagged_memory_enabled: bool = True
    chat_memory_maintenance_interval_seconds: int = Field(default=3600, ge=60, le=86400)
    chat_memory_max_chars: int = Field(default=4000, ge=256, le=8000)
    chat_memory_compression_max_tokens: int = Field(
        default=512,
        ge=64,
        le=4096,
    )
    chat_memory_compression_queue_capacity: int = Field(default=64, ge=1, le=1000)
    chat_db_pool_size: int = Field(default=8, ge=1, le=64)
    chat_db_timeout_seconds: int = Field(default=10, ge=1, le=60)
    chat_max_sessions: int = Field(default=1000, gt=0)
    # 同会话并发与底层 Agent 的八个执行名额对齐，超限立即拒绝而不等待。
    chat_max_concurrent_requests: int = Field(default=8, gt=0)
    chat_cooldown_seconds: float = Field(default=2, ge=0)
    chat_chunk_chars: int = Field(default=1200, gt=0)
    chat_max_reply_chars: int = Field(default=6000, gt=0)
    # 分条规则由模型声明边界，默认关闭以兼容已有提示词和持久化任务。
    chat_multi_reply_enabled: bool = False
    chat_multi_reply_max_messages: int = Field(default=3, ge=1, le=10)
    chat_multi_reply_interval_seconds: float = Field(
        default=1, ge=0, le=10, allow_inf_nan=False,
    )
    chat_multi_reply_prompt: str = Field(default=DEFAULT_MULTI_REPLY_PROMPT, max_length=8000)
    chat_queue_max_pending: int = Field(default=1000, ge=1, le=100_000)
    chat_queue_workers: int = Field(default=8, ge=1, le=64)
    chat_queue_media_workers: int = Field(default=1, ge=1, le=16)
    chat_queue_max_attempts: int = Field(default=3, ge=1, le=10)
    chat_queue_retry_initial_seconds: float = Field(
        default=2,
        gt=0,
        le=300,
        allow_inf_nan=False,
    )
    chat_queue_retry_max_seconds: float = Field(
        default=30,
        gt=0,
        le=300,
        allow_inf_nan=False,
    )
    chat_queue_job_ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    chat_queue_result_ttl_seconds: int = Field(
        default=1800,
        ge=60,
        le=86_400,
    )
    chat_naraka_timeout_seconds: float = Field(default=15, gt=0)
    chat_naraka_cooldown_seconds: float = Field(default=10, ge=0)
    chat_naraka_max_concurrent_requests: int = Field(default=2, gt=0)

    chat_allowed_groups: set[str] = Field(default_factory=set, repr=False)
    chat_allowed_users: set[str] = Field(default_factory=set, repr=False)
    chat_blocked_groups: set[str] = Field(default_factory=set, repr=False)
    chat_blocked_users: set[str] = Field(default_factory=set, repr=False)
    chat_allow_all: bool = False
    chat_group_shared_session: bool = False
    chat_priority: int = Field(default=50, ge=1)
    chat_reset_priority: int = Field(default=10, ge=1)

    chat_user_message_limit: int = Field(default=0, ge=0)
    chat_user_message_window_seconds: float = Field(default=86400, gt=0)
    chat_config_refresh_interval_seconds: float = Field(
        default=5,
        ge=1,
        le=300,
    )

    # 仅上传识图使用该视觉模型；聊天检索由当前 Agent 调用图库工具完成。
    chat_sticker_model: str = Field(default="", max_length=255)
    chat_sticker_vision_prompt: str = Field(default="", max_length=4000)
    chat_sticker_timeout_seconds: float = Field(default=60, gt=0, le=300, allow_inf_nan=False)

    @field_validator("chat_greeting_time_range", "chat_auto_speak_time_range")
    @classmethod
    def validate_active_time_range(cls, value: str) -> str:
        """仅接受完整分钟时段；相同起止时间不隐式解释为全天。"""
        if not value:
            return value
        if not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9]", value,
        ):
            raise ValueError("active time range requires HH:MM-HH:MM")
        if value[:5] == value[6:]:
            raise ValueError("active time range endpoints must differ")
        return value

    @field_validator("chat_mcp_services", "chat_mcp_allowed_hosts", mode="before")
    @classmethod
    def parse_mcp_json_lists(cls, value: object) -> object:
        """解析 dotenv 中的 JSON 列表，随后继续执行元素和长度约束。"""
        # NoneBot 对带长度约束的 Annotated 列表会保留字符串，需要在模型边界解码。
        return json.loads(value) if isinstance(value, str) else value

    @field_validator("chat_auto_speak_bot_id", mode="before")
    @classmethod
    def normalize_auto_speak_bot(cls, value: object) -> object:
        """允许环境文件中的空值及整数 QQ 号，不接受布尔值。"""
        if isinstance(value, str) and not value.strip():
            return None
        return str(value) if type(value) is int else value

    @field_validator("chat_auto_speak_bot_id")
    @classmethod
    def validate_auto_speak_bot(cls, value: SecretStr | None) -> SecretStr | None:
        """自动发言必须绑定一个有效机器人，避免发送到任意目标。"""
        if value is not None and not re.fullmatch(r"[1-9][0-9]{4,19}", value.get_secret_value()):
            raise ValueError("invalid auto-speak bot ID")
        return value

    @field_validator("chat_greeting_bot_id", mode="before")
    @classmethod
    def normalize_greeting_bot(cls, value: object) -> object:
        """允许配置文件留空及整数 QQ 号，拒绝布尔值。"""
        if isinstance(value, str) and not value.strip():
            return None
        return str(value) if type(value) is int else value

    @field_validator("chat_greeting_bot_id")
    @classmethod
    def validate_greeting_bot(cls, value: SecretStr | None) -> SecretStr | None:
        """问候发送者必须是明确的 QQ 号，不能把消息发往任意字符串。"""
        if value is not None and not re.fullmatch(
            r"[1-9][0-9]{4,19}", value.get_secret_value(),
        ):
            raise ValueError("invalid greeting bot ID")
        return value

    @field_validator("chat_auto_speak_groups", mode="before")
    @classmethod
    def normalize_auto_speak_groups(cls, value: object) -> set[str]:
        """统一 JSON 列表和逗号分隔群号，并在配置边界逐个校验。"""
        if isinstance(value, str):
            value = json.loads(value) if value.strip().startswith("[") else value.split(",")
        elif type(value) is int:
            value = [value]
        if not isinstance(value, (list, tuple, set, frozenset)):
            raise ValueError("invalid auto-speak groups")
        groups = {str(item).strip() for item in value if str(item).strip()}
        if len(groups) > 20:
            raise ValueError("auto-speak supports at most 20 group targets")
        if any(not re.fullmatch(r"[1-9][0-9]{0,19}", item) for item in groups):
            raise ValueError("invalid auto-speak group ID")
        return groups

    @field_validator("chat_greeting_groups", mode="before")
    @classmethod
    def normalize_greeting_groups(cls, value: object) -> set[str]:
        """按自动发言的群号格式校验多个问候目标，避免非法目标进入队列。"""
        if isinstance(value, str):
            value = json.loads(value) if value.strip().startswith("[") else value.split(",")
        elif type(value) is int:
            value = [value]
        if not isinstance(value, (list, tuple, set, frozenset)):
            raise ValueError("invalid greeting groups")
        groups = {str(item).strip() for item in value if str(item).strip()}
        if len(groups) > 20:
            raise ValueError("greeting supports at most 20 group targets")
        if any(not re.fullmatch(r"[1-9][0-9]{4,19}", item) for item in groups):
            raise ValueError("invalid greeting group ID")
        return groups

    @field_validator('chat_auto_decision_memory_cron')
    @classmethod
    def validate_memory_cron(cls, value: str, info: ValidationInfo) -> str:
        """定时模式必须有合法表达式，消息模式允许尚未设置 Cron。"""
        if value or info.data.get('chat_auto_decision_memory_trigger_mode') == 'cron':
            parse_memory_cron(value)
        return value

    @model_validator(mode="after")
    def validate_python_background_capabilities(self) -> "PluginConfig":
        """各项自动行为独立授权，开启后使用所配置的决策模型。"""
        if (
            (self.chat_auto_decision_enabled or self.chat_auto_decision_knowledge_enabled
             or self.chat_auto_decision_memory_buffer_enabled)
            and not self.chat_auto_decision_model.strip()
        ):
            raise ValueError("automatic decision requires an independent decision model")
        if self.chat_job_enabled and not self.chat_mcp_enabled:
            raise ValueError("Job requires chat MCP sessions")
        if (self.chat_auto_speak_trigger_mode == "interval"
                and self.chat_auto_speak_interval_seconds < 60):
            raise ValueError("auto-speak interval must be at least 60 seconds")
        if self.chat_auto_speak_enabled:
            if not (self.chat_auto_speak_bot_id and self.chat_auto_speak_groups):
                raise ValueError("auto-speak requires bot and groups")
            # 开启总决策后只依赖统一模型；关闭时保留原已配置的独立后端。
            if not self.chat_auto_decision_enabled:
                if self.chat_auto_speak_decision_backend == "laya":
                    if not self.chat_auto_speak_mcp_code:
                        raise ValueError("Laya auto-speak requires registered MCP code")
                elif not self.chat_auto_speak_decision_model.strip():
                    raise ValueError("LLM auto-speak requires an independent decision model")
            if not self.chat_group_recent_context_enabled:
                raise ValueError("auto-speak requires recent group context")
            if self.chat_max_concurrent_requests < 2:
                raise ValueError("auto-speak requires at least 2 concurrent AI requests")
        if self.chat_greeting_frequency != "off" and not (
            self.chat_greeting_bot_id and (self.chat_greeting_owner_id or self.chat_greeting_groups)
        ):
            raise ValueError("greeting requires bot and target")
        return self

    @field_validator("chat_tts_reference_audio_path", "chat_tts_reference_text", mode="before")
    @classmethod
    def blank_tts_reference_is_none(cls, value: object) -> object:
        """示例中留空的可选参考音频配置表示未设置。"""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("chat_memory_hindsight_url")
    @classmethod
    def validate_hindsight_url(cls, value: str | None) -> str | None:
        """校验 API 根地址并保留管理页面使用的可空文本类型。"""
        if value is None:
            return None
        url = AnyHttpUrl(value)
        if (
            url.username is not None or url.password is not None or url.query is not None
            or url.fragment is not None or url.path not in (None, "/")
        ):
            raise ValueError("Hindsight API 地址须为无凭据和路径的 HTTP(S) 根地址")
        return str(url)

    @model_validator(mode="after")
    def validate_hindsight_endpoint(self) -> "PluginConfig":
        """仅接受完整的连接设置和格式有效的可选凭据。"""
        url, bank = self.chat_memory_hindsight_url, self.chat_memory_hindsight_bank
        key = self.chat_memory_hindsight_api_key
        if (url is None) != (bank is None) or (key is not None and url is None):
            raise ValueError("Hindsight 需同时配置 API 根地址和 bank，凭据可选")
        if key is not None and not re.fullmatch(r"[!-~]{1,2048}", key.get_secret_value()):
            raise ValueError("Hindsight API 密钥含无效字符或长度超出限制")
        return self

    @field_validator("chat_local_workflow_base_url")
    @classmethod
    def validate_local_workflow_base_url(cls, value: str) -> str:
        """只接受不携带凭据和查询参数的固定 Comfy HTTP(S) 根地址。"""

        normalized = value.rstrip("/")
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("local workflow base URL must be an HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("local workflow base URL cannot contain userinfo")
        if parsed.query or parsed.fragment:
            raise ValueError("local workflow base URL cannot contain query or fragment")
        try:
            _ = parsed.port
        except ValueError as exc:
            raise ValueError("local workflow base URL contains an invalid port") from exc
        return normalized

    @field_validator("chat_local_workflow_directory", mode="before")
    @classmethod
    def blank_local_workflow_directory_is_none(cls, value: object) -> object:
        """允许数据库用空值表示不执行启动期目录同步。"""

        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("chat_local_workflow_directory")
    @classmethod
    def validate_local_workflow_directory(cls, value: str | None) -> str | None:
        """拒绝含控制字符的管理员工作流目录。"""

        if value is not None and any(
            unicodedata.category(character).startswith("C") for character in value
        ):
            raise ValueError("local workflow directory contains control characters")
        return value

    @field_validator("chat_mcp_mount_path")
    @classmethod
    def validate_mcp_mount_path(cls, value: str) -> str:
        if not re.fullmatch(r"/[A-Za-z0-9][A-Za-z0-9/_-]{0,63}", value) or value.endswith("/"):
            raise ValueError("chat_mcp_mount_path must be a bounded absolute path")
        return value

    @field_validator("chat_mcp_allowed_hosts")
    @classmethod
    def validate_mcp_allowed_hosts(cls, value: list[str]) -> list[str]:
        if any(
            not host or len(host) > 255 or any(character in host for character in "\r\n\0")
            for host in value
        ):
            raise ValueError("chat_mcp_allowed_hosts contains an invalid host")
        if len(set(value)) != len(value):
            raise ValueError("chat_mcp_allowed_hosts contains duplicates")
        return value

    @field_validator(
        "chat_memory_embedding_model",
        "chat_auto_speak_decision_model",
        "chat_auto_decision_model",
    )
    @classmethod
    def validate_model_id(cls, value: str) -> str:
        """独立系统模型仍需拒绝控制字符，聊天模型由 Agent 目录管理。"""
        if any(unicodedata.category(character) in {"Cc", "Cs"} for character in value):
            raise ValueError("model ID contains unsupported control characters")
        return value

    @field_validator("chat_llm_stop")
    @classmethod
    def validate_llm_stop(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 4:
            raise ValueError("chat_llm_stop must contain between 1 and 4 values")
        if any(not item.strip() or len(item) > 256 for item in value):
            raise ValueError("chat_llm_stop contains an invalid value")
        return value

    @field_validator("chat_llm_reasoning_effort")
    @classmethod
    def validate_reasoning_effort(cls, value: str | None) -> str | None:
        """只允许供应商协议约定的推理强度，空值保留模型默认行为。"""
        if value is not None and value not in REASONING_EFFORTS:
            raise ValueError("chat_llm_reasoning_effort is invalid")
        return value

    @field_validator("chat_mcp_services")
    @classmethod
    def validate_mcp_services(cls, value: list[str]) -> list[str]:
        """限制通用 MCP 服务 code，并保留 Laya 的专用授权开关。"""

        normalized = [item.strip() for item in value]
        if any(
            not _MCP_SERVICE_CODE.fullmatch(item) or item == "laya" for item in normalized
        ) or len(set(normalized)) != len(normalized):
            raise ValueError("MCP service codes are invalid or duplicated")
        return normalized

    @field_validator("chat_tts_url", mode="before")
    @classmethod
    def blank_tts_url_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("chat_tts_token", mode="before")
    @classmethod
    def blank_tts_token_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("chat_tts_url")
    @classmethod
    def validate_tts_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if any(
            character.isspace() or unicodedata.category(character).startswith("C")
            for character in value
        ):
            raise ValueError("chat_tts_url contains unsafe characters")
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("chat_tts_url must be an HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("chat_tts_url cannot contain userinfo")
        if parsed.query or parsed.fragment:
            raise ValueError("chat_tts_url cannot contain query or fragment")
        try:
            _ = parsed.port
        except ValueError as exc:
            raise ValueError("chat_tts_url contains an invalid port") from exc
        return value

    @field_validator("chat_tts_model", "chat_tts_voice")
    @classmethod
    def validate_tts_identifier(cls, value: str) -> str:
        if any(unicodedata.category(character).startswith("C") for character in value):
            raise ValueError("TTS model and voice cannot contain control characters")
        return value

    @field_validator(
        "chat_tts_reference_audio_path",
        "chat_tts_reference_text",
        "chat_tts_output_directory",
    )
    @classmethod
    def validate_tts_local_value(cls, value: str | None) -> str | None:
        if value is not None and any(
            unicodedata.category(character).startswith("C") for character in value
        ):
            raise ValueError("GPT-SoVITS setting contains control characters")
        return value

    @field_validator("chat_keyword_at_replies")
    @classmethod
    def validate_keyword_at_replies(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_KEYWORD_RULES:
            raise ValueError(f"keyword replies support at most {MAX_KEYWORD_RULES} rules")

        normalized_rules: dict[str, str] = {}
        normalized_keywords: set[str] = set()
        for raw_keyword, raw_reply in value.items():
            keyword = raw_keyword.strip()
            reply = raw_reply.strip()
            comparable_keyword = normalize_keyword(keyword)
            if (
                not keyword
                or len(keyword) > MAX_KEYWORD_CHARS
                or contains_disallowed_control(keyword)
            ):
                raise ValueError("keyword reply contains an invalid keyword")
            if (
                not reply
                or len(reply) > MAX_KEYWORD_REPLY_CHARS
                or contains_disallowed_control(reply, allow_layout=True)
            ):
                raise ValueError("keyword reply contains invalid reply text")
            if comparable_keyword in normalized_keywords:
                raise ValueError("keyword reply contains duplicate normalized keywords")
            normalized_keywords.add(comparable_keyword)
            normalized_rules[keyword] = reply
        return normalized_rules

    @field_validator("chat_session_secret")
    @classmethod
    def validate_session_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("chat_session_secret must contain at least 32 characters")
        return value


    @field_validator("onebot_v11_access_token")
    @classmethod
    def validate_onebot_access_token(cls, value: SecretStr) -> SecretStr:
        """认证头不能包含控制或代理字符，校验错误不披露 Token 内容。"""
        plain = value.get_secret_value()
        if len(plain) < 32:
            raise ValueError("onebot_v11_access_token must contain at least 32 characters")
        if any(unicodedata.category(character) in {"Cc", "Cs"} for character in plain):
            raise ValueError("onebot_v11_access_token contains invalid control characters")
        return value

    @field_validator("onebot_v11_account_tokens", mode="before")
    @classmethod
    def preserve_onebot_account_secrets(cls, value: object) -> object:
        """凭据按原字面值校验，避免通用空白清理把非法认证头静默改成另一个密钥。"""
        if isinstance(value, dict):
            return {key: SecretStr(token) if isinstance(token, str) else token
                    for key, token in value.items()}
        return value

    @field_validator("onebot_v11_account_tokens")
    @classmethod
    def validate_onebot_account_tokens(cls, values: dict[str, SecretStr]) -> dict[str, SecretStr]:
        """账号与密钥一一绑定，拒绝复用、展示掩码和无法放入认证头的值。"""
        seen: set[str] = set()
        for account_id, token in values.items():
            if not re.fullmatch(r"[1-9][0-9]{4,19}", account_id):
                raise ValueError("OneBot account ID is invalid")
            plain = cls.validate_onebot_access_token(token).get_secret_value()
            if set(plain) == {"*"} or plain in seen:
                raise ValueError("OneBot accounts must use distinct valid tokens")
            seen.add(plain)
        return values

    @field_validator("onebot_v11_accounts")
    @classmethod
    def validate_onebot_accounts(
        cls, values: dict[str, OneBotAccountConnection],
    ) -> dict[str, OneBotAccountConnection]:
        """完整账号配置使用统一地址与凭据约束，旧 Token 映射仅作为迁移来源。"""
        return validate_account_connections(values)

    @field_validator(
        "chat_naraka_cookie",
        "chat_naraka_heybox_id",
        "chat_naraka_default_role_id",
        mode="before",
    )
    @classmethod
    def blank_optional_naraka_value_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        return value

    @field_validator("chat_naraka_cookie")
    @classmethod
    def validate_naraka_cookie(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        cookie = value.get_secret_value()
        if not cookie or len(cookie) > 8192 or any(char in cookie for char in "\r\n\0"):
            raise ValueError("invalid Naraka cookie")
        return value

    @field_validator("chat_naraka_heybox_id")
    @classmethod
    def validate_naraka_heybox_id(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        account_id = value.get_secret_value()
        if not account_id.isdigit() or len(account_id) > 32:
            raise ValueError("invalid Naraka account ID")
        return value

    @field_validator("chat_naraka_default_role_id")
    @classmethod
    def validate_naraka_default_role_id(
        cls,
        value: SecretStr | None,
    ) -> SecretStr | None:
        if value is None:
            return None
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", value.get_secret_value()):
            raise ValueError("invalid Naraka default role ID")
        return value

    @field_validator(
        "chat_naraka_server",
        "chat_naraka_season",
        "chat_naraka_battle_tid",
        mode="before",
    )
    @classmethod
    def validate_naraka_query_identifier(cls, value: object) -> str:
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if not isinstance(value, str):
            raise ValueError("invalid Naraka query identifier")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value):
            raise ValueError("invalid Naraka query identifier")
        return value

    @model_validator(mode="before")
    @classmethod
    def inherit_legacy_memory_compression_switch(cls, value: object) -> object:
        """旧配置缺少独立压缩开关时沿用原开关，显式保存后两者互不覆盖。"""
        if (
            isinstance(value, Mapping)
            and "chat_memory_compression_enabled" not in value
            and "chat_memory_enabled" in value
        ):
            return dict(value) | {"chat_memory_compression_enabled": value["chat_memory_enabled"]}
        return value

    @model_validator(mode="after")
    def validate_reply_limits(self) -> "PluginConfig":
        if self.chat_chunk_chars > self.chat_max_reply_chars:
            raise ValueError("chat_chunk_chars cannot exceed max reply chars")
        if self.chat_reset_priority >= self.chat_priority:
            raise ValueError("reset priority must be lower than chat priority")
        if (
            self.chat_queue_retry_max_seconds
            < self.chat_queue_retry_initial_seconds
        ):
            raise ValueError("queue retry maximum cannot be less than initial delay")
        if self.chat_queue_result_ttl_seconds < self.chat_queue_job_ttl_seconds:
            raise ValueError("queue result TTL cannot be less than job TTL")
        if (
            self.onebot_v11_access_token.get_secret_value()
            == self.chat_session_secret.get_secret_value()
        ):
            raise ValueError("OneBot access token and session secret must be different")
        if any(token.get_secret_value() == self.chat_session_secret.get_secret_value()
               for token in self.onebot_v11_account_tokens.values()):
            raise ValueError("OneBot access token and session secret must be different")
        account_tokens = {key: value for key, value in self.onebot_v11_account_tokens.items()
                          if key not in self.onebot_v11_accounts}
        account_tokens.update({key: value.access_token
                               for key, value in self.onebot_v11_accounts.items()})
        self.validate_onebot_account_tokens(account_tokens)
        if any(secret == self.chat_session_secret
               for connection in self.onebot_v11_accounts.values()
               for secret in (connection.access_token, connection.http_secret)):
            raise ValueError("OneBot secrets and session secret must be different")
        has_cookie = self.chat_naraka_cookie is not None
        has_account_id = self.chat_naraka_heybox_id is not None
        if has_cookie != has_account_id:
            raise ValueError("Naraka credentials must be configured together")
        if has_cookie:
            assert self.chat_naraka_cookie is not None
            cookie = self.chat_naraka_cookie.get_secret_value()
            cookie_names = {
                part.partition("=")[0].strip() for part in cookie.split(";") if "=" in part
            }
            required = {"pkey", "x_heybox_id", "x_pkey", "x_xhh_tokenid"}
            if not required.issubset(cookie_names):
                raise ValueError("Naraka cookie is missing required fields")
        if self.chat_local_workflow_enabled:
            if not self.chat_image_generation_enabled:
                raise ValueError("local workflow requires image generation to be enabled")
            if not self.chat_mcp_enabled:
                raise ValueError("local workflow requires MCP to be enabled")
        return self


class RuntimeConfig(PluginConfig):
    """合并启动静态配置与数据库动态配置后的有效快照，供业务统一校验和消费。"""

    app_enabled_plugins: list[str] = Field(default_factory=lambda: ["qqbot"])
    agent_bot_napcat_mode: Literal["external", "managed"] = "external"
    agent_bot_napcat_webui_port: int = Field(default=6099, ge=1, le=65535)
    agent_bot_comfy_python: str | None = Field(default=None, min_length=1, max_length=1024)
    agent_bot_comfy_directory: str | None = Field(default=None, min_length=1, max_length=1024)
    agent_bot_comfy_args: list[str] = Field(default_factory=list, max_length=128)

    @field_validator("agent_bot_comfy_python", "agent_bot_comfy_directory", mode="before")
    @classmethod
    def normalize_comfy_launch_path(cls, value: object) -> object:
        """空路径明确表示未配置；控制字符不能进入本机进程参数。"""
        if isinstance(value, str):
            if not value.strip():
                return None
            if any(ord(char) < 32 for char in value):
                raise ValueError("Comfy launch path contains control characters")
        return value

    @field_validator("agent_bot_comfy_args")
    @classmethod
    def validate_comfy_launch_args(cls, values: list[str]) -> list[str]:
        """监听目标由服务地址唯一决定，附加参数不能覆盖监听地址或端口。"""
        if any(not value or len(value) > 4096 or any(ord(c) < 32 for c in value)
               or (value.startswith("--") and any(
                   reserved.startswith(value.split("=", 1)[0])
                   for reserved in ("--listen", "--port")
               )) for value in values):
            raise ValueError("Comfy launch arguments are invalid")
        return values

    @field_validator("app_enabled_plugins")
    @classmethod
    def validate_enabled_plugins(cls, value: list[str]) -> list[str]:
        """只允许内置插件 ID，数据库配置不能触发任意模块导入。"""
        from agent_bot.plugins.catalog import BUILTIN_PLUGIN_IDS

        if len(set(value)) != len(value) or set(value) - BUILTIN_PLUGIN_IDS:
            raise ValueError("unknown or duplicate enabled plugin ID")
        return value

    driver: str = Field(default="~fastapi+~websockets", min_length=1)
    host: IPvAnyAddress = IPv4Address("127.0.0.1")  # type: ignore[assignment]
    port: int = Field(default=8080, ge=1, le=65535)
    log_level: int | str = "INFO"
    api_timeout: float | None = Field(default=30, gt=0)
    superusers: set[str] = Field(default_factory=set, repr=False)
    nickname: set[str] = Field(default_factory=set, repr=False)
    command_start: set[str] = Field(default_factory=lambda: {"/"})
    command_sep: set[str] = Field(default_factory=lambda: {"."})
    session_expire_timeout: timedelta = Field(
        default=timedelta(minutes=2),
        gt=timedelta(0),
    )

    onebot_v11_secret: SecretStr | None = Field(default=None, repr=False)
    onebot_v11_ws_urls: set[WSUrl] = Field(default_factory=set, repr=False)
    onebot_v11_api_roots: dict[str, AnyUrl] = Field(default_factory=dict, repr=False)

    @field_validator("nickname")
    @classmethod
    def normalize_bot_names(cls, values: set[str]) -> set[str]:
        """清理触发名称的首尾空白并去重，空列表表示仅靠 At 或回复触发。"""
        return {name.strip() for name in values if name.strip()}

    @field_validator("session_expire_timeout", mode="before")
    @classmethod
    def parse_session_timeout_seconds(cls, value: object) -> object:
        """环境文件中的数值按秒解析，同时保留标准时长字符串支持。"""
        if isinstance(value, str) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value.strip()):
            return float(value)
        return value

    @field_validator("onebot_v11_secret", mode="before")
    @classmethod
    def blank_optional_onebot_secret_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("onebot_v11_ws_urls")
    @classmethod
    def reject_onebot_ws_url_userinfo(cls, values: set[WSUrl]) -> set[WSUrl]:
        if any(
            value.username is not None
            or value.password is not None
            or value.query is not None
            or value.fragment is not None
            for value in values
        ):
            raise ValueError("onebot_v11_ws_urls cannot contain userinfo, query, or fragment")
        return values

    @field_validator("onebot_v11_api_roots")
    @classmethod
    def reject_onebot_api_root_userinfo(
        cls,
        values: dict[str, AnyUrl],
    ) -> dict[str, AnyUrl]:
        if any(
            value.username is not None
            or value.password is not None
            or value.query is not None
            or value.fragment is not None
            for value in values.values()
        ):
            raise ValueError("onebot_v11_api_roots cannot contain userinfo, query, or fragment")
        return values


CONFIG_DESCRIPTIONS: dict[str, str] = {
    "chat_auto_decision_enabled": "统一自动决策总开关",
    "chat_auto_decision_mood_enabled": "启用 Agent 心情",
    "chat_auto_decision_person_profile_enabled": "启用人物档案归纳",
    "chat_auto_decision_memory_trigger_mode": "记忆归纳触发模式",
    "chat_auto_decision_memory_cron": "记忆归纳 Cron",
    "chat_auto_decision_knowledge_enabled": "启用知识收录判断",
    "chat_auto_decision_memory_buffer_enabled": "启用 QQ 语境记忆缓冲 (使用统一决策模型)",
    "chat_memory_buffer_promotion": (
        "话题晋级规则：strategy 选 message_count 或 message_count_or_self_report；"
        "min_messages 为独立消息数，范围为 1 至 1000；"
        "early_signals 可选 preference、agreement、fact、task"
    ),
    "chat_memory_hindsight_url": "Hindsight API 根地址；配置后发送已审核通用知识与知识检索词",
    "chat_memory_hindsight_bank": "Hindsight bank ID",
    "chat_memory_hindsight_api_key": "Hindsight API 密钥",
    "chat_auto_decision_model": "统一自动决策模型",
    "chat_auto_decision_timeout_seconds": "统一自动决策超时秒数",
    "chat_sticker_model": "表情包上传识图模型",
    "chat_sticker_vision_prompt": "表情包自定义识图要求",
    "chat_sticker_timeout_seconds": "表情包上传识图超时 (秒)",
    "app_enabled_plugins": "启用的内置插件 (重启生效)",
    "agent_bot_napcat_mode": "NapCat 静态模式 (插件启动仅作用于当前实例)",
    "agent_bot_napcat_webui_port": "NapCat 登录页端口 (启动配置，重启生效)",
    "agent_bot_comfy_python": "ComfyUI Python 解释器路径 (启动配置，重启生效)",
    "agent_bot_comfy_directory": "ComfyUI 目录 (包含 main.py，重启生效)",
    "agent_bot_comfy_args": "ComfyUI 附加启动参数 (JSON 字符串数组，重启生效)",
    # AI 服务
    "chat_python_agent_code": "角色 选择",
    "chat_system_prompt": "系统提示词(可留空)",
    "chat_llm_max_tokens": "LLM 最大生成 Token 数",
    "chat_llm_context_max_chars": "LLM 上下文最大字符数",
    "chat_llm_context_compression_threshold_percent": "上下文压缩阈值 (%)",
    "chat_llm_temperature": "LLM Temperature 采样参数",
    "chat_llm_top_p": "LLM Top P 采样参数",
    "chat_llm_top_k": "LLM Top K 采样参数",
    "chat_llm_min_p": "LLM Min P 采样参数",
    "chat_llm_presence_penalty": "LLM 存在惩罚",
    "chat_llm_frequency_penalty": "LLM 频率惩罚",
    "chat_llm_repetition_penalty": "LLM 重复惩罚",
    "chat_llm_stop": "LLM 停止序列",
    "chat_llm_reasoning_effort": "LLM 推理强度 (可选)",
    "chat_llm_forward_user_name": "是否额外发送当前 QQ 昵称元数据",
    "chat_agent_max_steps": "Agent 工具调用次数上限 (默认 5，留空不限次数)",
    "chat_mcp_services": "未指定 Agent 时使用的远程服务 code 列表",
    "chat_web_search_enabled": "是否为普通 QQ 对话启用网页读取 (不控制独立 MCP 搜索)",
    "chat_web_search_max_steps": "联网搜索 Agent 最大推理步数",
    "chat_image_recognition_enabled": "是否识别 QQ 消息中的图片素材",
    "chat_max_images_per_message": "单条消息最多识别的图片数量",
    "chat_image_generation_enabled": "图片生成开关，本地工作流启用前也需开启",
    "chat_image_timeout_seconds": "图片生成请求超时秒数",
    "chat_image_response_format": "图片生成输出格式",
    "chat_image_max_bytes": "单张生成图片最大字节数",
    "chat_local_workflow_enabled": "是否使用本地 Comfy 工作流替代云端生图",
    "chat_local_workflow_base_url": "本地 ComfyUI 服务根地址",
    "chat_local_workflow_directory": "启动期工作流 JSON 导入目录",
    "chat_local_workflow_default_key": "/画图命令使用的默认工作流键",
    "chat_local_workflow_timeout_seconds": "本地 Comfy 工作流总超时秒数",
    "chat_keyword_at_replies": "群聊关键词到 @ 回复文本的映射",
    "chat_auto_mention_enabled": "是否自动识别群聊前 20 字内明确要求代发的 @ 人指令",
    "chat_mention_tool_enabled": "是否允许 Agent 调用群成员 @ 工具",
    "chat_tts_enabled": "是否授权 LLM 自主生成语音回复",
    "chat_tts_url": "GPT-SoVITS /tts 完整接口地址",
    "chat_tts_token": "已废弃，运行时不使用：旧 TTS 服务鉴权令牌",
    "chat_tts_model": "原生音频生成模型 (供应商 / 模型)",
    "chat_tts_voice": "原生音频输出音色",
    "chat_tts_response_format": "原生音频输出格式",
    "chat_tts_speed": "GPT-SoVITS 固定语速倍率",
    "chat_tts_timeout_seconds": "原生音频请求超时秒数",
    "chat_tts_max_input_chars": "单次原生音频请求最大输入字符数",
    "chat_tts_max_audio_bytes": "单次原生音频最大字节数",
    "chat_tts_reference_audio_path": "GPT-SoVITS 固定参考音频路径",
    "chat_tts_reference_text": "GPT-SoVITS 固定参考音频文本",
    "chat_tts_reference_language": "GPT-SoVITS 参考文本语言",
    "chat_tts_text_language": "GPT-SoVITS 目标文本语言",
    "chat_tts_output_directory": "GPT-SoVITS 生成音频目录",
    "chat_mcp_enabled": "是否启用 Chat MCP 工具服务",
    "chat_mcp_mount_path": "Chat MCP 服务挂载路径",
    "chat_mcp_allowed_hosts": "Chat MCP Host 请求白名单",
    "chat_mcp_session_ttl_seconds": "Chat MCP 请求上下文有效秒数",
    "chat_mcp_max_sessions": "Chat MCP 最大并发上下文数",
    "chat_session_secret": "会话密钥 (HMAC 生成会话 ID)",
    # OneBot 连接
    "onebot_v11_access_token": "旧版单账号 OneBot 访问令牌",
    "onebot_v11_account_tokens": "QQ 账号独立 WebSocket 密钥",
    "onebot_v11_accounts": "按 QQ 绑定的连接器、OneBot 连接方式、地址和密钥",
    "onebot_v11_secret": "OneBot HTTP 上报签名密钥",
    "onebot_v11_ws_urls": "OneBot WebSocket 地址列表",
    "onebot_v11_api_roots": "OneBot HTTP API 根地址",
    # NoneBot 运行时
    "driver": "NoneBot 驱动",
    "host": "监听地址",
    "port": "监听端口",
    "log_level": "日志级别",
    "api_timeout": "API 超时时间 (秒)",
    "superusers": "机器人主人 QQ 号列表 (超级用户，保存后热刷新)",
    "nickname": "机器人名称与触发别名",
    "command_start": "命令前缀",
    "command_sep": "命令分隔符",
    "session_expire_timeout": "会话过期时间 (秒)",
    # 聊天行为
    "chat_timeout_seconds": "AI 调用超时 (秒)",
    "chat_max_input_chars": "单条消息最大输入字数",
    "chat_history_turns": "历史对话保留轮数",
    "chat_history_max_chars": "历史对话最大字符数",
    "chat_group_recent_context_enabled": "是否读取当前群最近普通文本",
    "chat_group_recent_context_messages": "当前群最近文本消息条数",
    "chat_group_recent_context_max_chars": "当前群最近文本最大字符数",
    "chat_group_recent_context_ttl_seconds": "当前群最近文本存活时间 (秒)",
    "chat_memory_enabled": "是否启用会话心智记忆",
    "chat_memory_compression_enabled": "是否启用会话自动压缩",
    "chat_memory_embedding_model": (
        "长期记忆 Embedding 模型 (供应商 / 模型)，留空使用本地关键词检索"
    ),
    "chat_tagged_memory_enabled": "是否启用由 LLM 自主存取的标签记忆工具",
    "chat_memory_maintenance_interval_seconds": "记忆维护间隔 (秒，60-86400)",
    "chat_memory_max_chars": "单会话心智记忆最大字符数",
    "chat_memory_compression_max_tokens": "记忆压缩最大生成 Token 数",
    "chat_memory_compression_queue_capacity": "后台记忆压缩最多等待会话数",
    "chat_db_pool_size": "聊天数据库共享连接池容量 (重启生效)",
    "chat_db_timeout_seconds": "聊天数据库连接等待与读写超时秒数 (重启生效)",
    "chat_max_sessions": "最大并发会话数",
    "chat_max_concurrent_requests": "最大并发 AI 请求数 (满额立即拒绝)",
    "chat_cooldown_seconds": "非排队聊天冷却时间 (秒)",
    "chat_chunk_chars": "回复分段字符数",
    "chat_max_reply_chars": "单次回复最大字符数",
    "chat_multi_reply_enabled": "自动多条回复：按模型 JSON 列表逐条发送",
    "chat_multi_reply_max_messages": "自动多条回复最多消息数 (1-10 条)",
    "chat_multi_reply_interval_seconds": "自动多条回复发送间隔 (0-10 秒)",
    "chat_multi_reply_prompt": "自动多条回复提示词 (程序自动追加 JSON 协议与条数限制)",
    "chat_queue_max_pending": "Redis 对话队列最大待处理任务数",
    "chat_queue_workers": "对话队列文本并发工作数 (重启生效，满额立即拒绝)",
    "chat_queue_media_workers": "Redis 对话队列媒体并发工作数",
    "chat_queue_max_attempts": "对话任务最大尝试次数",
    "chat_queue_retry_initial_seconds": "对话任务首次重试等待秒数",
    "chat_queue_retry_max_seconds": "对话任务最大重试等待秒数",
    "chat_queue_job_ttl_seconds": "对话任务最长存活秒数",
    "chat_queue_result_ttl_seconds": "已生成待发送结果存活秒数",
    # 权限
    "chat_allowed_groups": "私聊白名单群列表",
    "chat_allowed_users": "私聊白名单用户列表",
    "chat_blocked_groups": "群聊黑名单列表",
    "chat_blocked_users": "用户黑名单列表",
    "chat_allow_all": "是否允许所有私聊",
    "chat_group_shared_session": "群聊是否共享会话",
    "chat_priority": "聊天命令优先级",
    "chat_reset_priority": "重置命令优先级",
    # 消息限制
    "chat_user_message_limit": "用户消息条数限制 (0=不限制)",
    "chat_user_message_window_seconds": "消息限制时间窗口 (秒)",
    "chat_config_refresh_interval_seconds": "配置自动刷新间隔 (秒)",
    # 永劫无间
    "chat_naraka_cookie": "永劫无间 Heybox Cookie",
    "chat_naraka_heybox_id": "永劫无间 Heybox 账号 ID",
    "chat_naraka_default_role_id": "永劫无间默认角色 ID",
    "chat_naraka_server": "永劫无间服务器",
    "chat_naraka_season": "旧版兼容；当前赛季从响应读取",
    "chat_naraka_battle_tid": "旧版兼容；当前战斗类型从响应读取",
    "chat_naraka_timeout_seconds": "永劫查询超时 (秒)",
    "chat_naraka_cooldown_seconds": "永劫查询冷却时间 (秒)",
    "chat_naraka_max_concurrent_requests": "永劫查询最大并发数",
    # 自动发言
    "chat_job_enabled": "启用一次性与周期定时 Agent 任务、结果轮询和投递确认",
    "chat_job_poll_seconds": "任务执行检查和结果轮询间隔秒数，范围 1-60",
    "chat_active_actions_paused": (
        "宿主主动行动总暂停：任务、持续智能体及群主动发言停止新执行与后续发送"
    ),
    "chat_autonomy_capture_enabled": "为已有持续身份归档真实会话事件并恢复身份设定，默认关闭",
    "chat_greeting_time_range": "主动问候生效时间段",
    "chat_auto_speak_time_range": "自动回复生效时间段",
    "chat_auto_speak_enabled": "是否启用自动发言",
    "chat_auto_speak_decision_backend": "自动发言决策方式",
    "chat_auto_speak_decision_model": "自动发言决策模型",
    "chat_auto_speak_llm_prompt": "自动发言 LLM 决策提示词",
    "chat_auto_speak_mcp_code": "已登记的自动发言决策 MCP 服务 code (仅调用 laya_predict)",
    "chat_auto_speak_bot_id": "自动发言机器人 QQ 号",
    "chat_auto_speak_groups": "自动发言目标群列表",
    "chat_auto_speak_trigger_mode": "自动发言触发方式：interval 定时或 message 群消息",
    "chat_auto_speak_prompt": "自动发言补充规则 (可留空，沿用现有人设与自动回复规则)",
    "chat_auto_speak_laya_prompt": "自动发言决策指令",
    "chat_auto_speak_initial_delay_seconds": "定时模式启动等待秒数",
    "chat_auto_speak_interval_seconds": "定时模式轮次间隔秒数，至少 60 秒",
    "chat_auto_speak_message_interval_seconds": "消息模式同群决策最短间隔秒数，0 表示不限制",
    "chat_auto_speak_max_reply_chars": "自动发言最大回复字数",
    "chat_greeting_frequency": "主动问候频率：关闭、低频(1小时)、中频(30分钟)或高频(10分钟)",
    "chat_greeting_bot_id": "主动问候发送机器人 QQ 号",
    "chat_greeting_owner_id": "主动问候主人 QQ 号",
    "chat_greeting_prompt": "主动问候提示词",
    "chat_greeting_groups": "主动问候目标群列表",
}
