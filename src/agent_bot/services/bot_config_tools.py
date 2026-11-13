"""真实 QQ 会话可查询脱敏配置，仅机器人主人可以修改配置。"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agent_bot.admin.models import SettingsSnapshot, SettingsUpdate
from agent_bot.admin.settings import SettingsService
from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.contracts import AgentUpdate
from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.contracts import ModelUpdate
from agent_bot.ai.database import query
from agent_bot.ai.errors import AiError
from agent_bot.database_pool import finish_database_write
from agent_bot.services.chat_tools import ChatToolContext, ChatToolError
from agent_bot.settings import SettingsError, SettingsRevisionConflictError, SettingsValidationError

BOT_CONFIG_TOOLS = frozenset({"bot_config_get", "bot_config_update"})
ConfigTarget = Literal["settings", "agent_bot_agent", "agent_bot_ai_model"]
# 只有固定业务提示可跨 Chat MCP 桥公开；不透传数据库、文件或校验异常正文。
CONFIG_TOOL_ERROR_MESSAGES = {
    "FORBIDDEN": "查询配置需要 QQ 会话，修改配置仅限机器人主人。",
    "CONFIG_CONFLICT": "配置已被修改，请重新查询版本后提交，不要直接重试旧修改。",
    "CONFIG_INVALID": "配置目标、记录或字段无效；只能修改查询结果中可编辑的非密钥字段。",
    "CONFIG_UNAVAILABLE": "配置服务不可用，请检查数据库或启动文件权限。",
    "RESULT_TOO_LARGE": "配置值超过聊天工具展示上限，请在管理页面查看。",
}


class BotConfigGetArguments(BaseModel):
    """配置与两个固定目录共用查询入口，不接受任意表名、身份或文件路径。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    target: ConfigTarget = Field(default="settings", description="全局配置、Agent 目录或模型目录")
    id: int | None = Field(default=None, ge=1, description="查询目录中的单条记录；全局配置不传")
    names: list[str] = Field(default_factory=list, max_length=20)
    query: str = Field(default="", max_length=200)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=10, ge=1, le=20)

    @model_validator(mode="after")
    def validate_target(self) -> BotConfigGetArguments:
        """记录身份只适用于目录，防止误将目录请求解释成全局查询。"""
        if self.target == "settings" and self.id is not None:
            raise ValueError("settings have no record id")
        return self


class BotConfigUpdateArguments(BaseModel):
    """目录使用记录版本，全局设置使用快照版本，单次更新只有一个明确目标。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    target: ConfigTarget = "settings"
    id: int | None = Field(default=None, ge=1)
    expected_revision: int = Field(ge=1)
    startup_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    values: dict[str, Any] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_target(self) -> BotConfigUpdateArguments:
        """目录必须明确指定记录，不允许批量写入或借用启动文件版本。"""
        if self.target == "settings":
            if self.id is not None:
                raise ValueError("settings have no record id")
        elif self.id is None or self.startup_revision is not None:
            raise ValueError("catalog updates require id and record revision")
        return self


def _error(code: str) -> ChatToolError:
    """公开提示只取服务端常量，不拼接原始参数或上游错误。"""
    return ChatToolError(code, CONFIG_TOOL_ERROR_MESSAGES[code])


class BotConfigTools:
    """复用管理配置服务，查询绑定 QQ 会话，修改还须核对当前主人名单。"""

    def __init__(self, settings: SettingsService) -> None:
        """目录复用配置服务的同一数据库和连接所有者，不读取第二份启动环境。"""
        self.settings = settings
        self.agents = AgentCatalog(settings.store.params, connect=settings.store.connect)
        self.models = AiCatalog(settings.store.params, connect=settings.store.connect)

    def _authorize(self, context: ChatToolContext, *, require_owner: bool = True) -> None:
        """查询不限制主人，修改每次复核当前名单，避免旧令牌保留已撤销权限。"""
        context.ensure_active()
        if (
            not context.bot_user_id
            or (require_owner and context.user_id not in self.settings.runtime.config.superusers)
        ):
            raise _error("FORBIDDEN")

    async def get(self, arguments: dict[str, object], context: ChatToolContext) -> dict:
        """向已授权 QQ 会话提供脱敏快照；秘密只展示设置状态，不限制主人。"""
        self._authorize(context, require_owner=False)
        args = BotConfigGetArguments.model_validate(arguments)
        if args.target != "settings":
            try:
                return await self._get_catalog(args)
            except AiError as error:
                raise self._catalog_error(error) from error
        try:
            snapshot = await asyncio.to_thread(self.settings.read)
        except SettingsError as error:
            raise _error("CONFIG_UNAVAILABLE") from error
        names = set(args.names)
        if names - {field.name for field in snapshot.fields}:
            raise _error("CONFIG_INVALID")
        query = args.query.strip().casefold()
        fields = [field for field in snapshot.fields
                  if (not names or field.name in names)
                  and (not query or query in field.name.casefold()
                       or query in field.description.casefold())]
        page = fields[args.offset:args.offset + args.limit]
        return {
            "database_revision": snapshot.database_revision,
            "applied_revision": snapshot.applied_revision,
            "startup_revision": snapshot.startup_revision,
            "restart_required_fields": snapshot.restart_required_fields,
            "fields": [field.model_copy(update={
                "read_only": field.read_only or field.kind == "secret",
            }).model_dump(mode="json") for field in page],
            "total": len(fields),
            "next_offset": (args.offset + len(page)
                            if args.offset + len(page) < len(fields) else None),
        }

    async def update(self, arguments: dict[str, object], context: ChatToolContext) -> dict:
        """先校验完整草稿，再提交事务；已开始的写入在取消时也必须完成收尾。"""
        self._authorize(context)
        try:
            args = BotConfigUpdateArguments.model_validate(arguments)
            if args.target != "settings":
                return await self._update_catalog(args, context)
            snapshot = await asyncio.to_thread(self.settings.read)
            editable = {field.name for field in snapshot.fields
                        if not field.read_only and field.kind != "secret"}
            if not set(args.values) <= editable:
                raise _error("CONFIG_INVALID")
            request = SettingsUpdate.model_validate(args.model_dump(
                exclude_none=True, exclude={"target", "id"},
            ))

            def save() -> SettingsSnapshot:
                """写入前再验证截止时间和身份，不在聊天租约内等待热刷新。"""
                self._authorize(context)
                return self.settings.update(request)

            saved = await finish_database_write(save)
        except SettingsRevisionConflictError as error:
            raise _error("CONFIG_CONFLICT") from error
        except (ValidationError, SettingsValidationError) as error:
            raise _error("CONFIG_INVALID") from error
        except SettingsError as error:
            raise _error("CONFIG_UNAVAILABLE") from error
        except AiError as error:
            raise self._catalog_error(error) from error
        # 响应只报告变更字段和版本，避免大配置在提交成功后因结果超限被误报为失败。
        return {
            "changed_fields": sorted(args.values),
            "database_revision": saved.database_revision,
            "applied_revision": saved.applied_revision,
            "startup_revision": saved.startup_revision,
            "restart_required_fields": saved.restart_required_fields,
            "message": ("配置已保存；需重启字段请手动重启后端生效，其余字段等待自动刷新。"
                        if saved.restart_required_fields else "配置已保存，等待自动刷新生效。"),
        }

    @staticmethod
    def _catalog_error(error: AiError) -> ChatToolError:
        """目录异常只公开固定分类，不回显 SQL、提示词或供应商信息。"""
        return _error("CONFIG_CONFLICT" if error.status_code == 409 else
                      "CONFIG_INVALID" if error.status_code < 500 else "CONFIG_UNAVAILABLE")

    @staticmethod
    def _editable_catalog_fields(target: ConfigTarget) -> set[str]:
        """图片上传和旧执行预算留在原管理入口，聊天工具只编辑当前有效目录字段。"""
        model = AgentUpdate if target == "agent_bot_agent" else ModelUpdate
        return set(model.model_fields) - {"expected_revision", "portrait", "max_steps"}

    async def _get_catalog(self, args: BotConfigGetArguments) -> dict:
        """固定表与列白名单分页查询，只返回公开目录视图，不读取供应商凭据。"""
        agent = args.target == "agent_bot_agent"
        catalog = self.agents if agent else self.models
        columns = ("name", "code", "description") if agent else ("alias", "upstream_model")
        conditions, params = [], []
        if args.id is not None:
            conditions.append("id=%s")
            params.append(args.id)
        text = args.query.strip()
        if text:
            conditions.append("(" + " OR ".join(f"{name} LIKE %s" for name in columns) + ")")
            params.extend([f"%{text}%"] * len(columns))
        where = " WHERE " + " AND ".join(conditions) if conditions else ""

        def read(connection):
            """动态 SQL 标识符仅来自枚举与服务端常量，所有模型输入使用参数绑定。"""
            total = query(connection, f"SELECT COUNT(*) AS total FROM {args.target}" + where,
                          tuple(params), one=True)["total"]
            rows = query(connection, f"SELECT id FROM {args.target}" + where
                         + " ORDER BY id LIMIT %s OFFSET %s",
                         (*params, args.limit, args.offset))
            return total, [catalog._get(connection, "agent" if agent else "model", row["id"])
                           .model_dump(mode="json") for row in rows]

        total, items = await catalog.run(read)
        if args.id is not None and not total:
            raise _error("CONFIG_INVALID")
        available = (set(AgentUpdate.model_fields) | {"id", "revision", "created_at", "updated_at",
                                                    "is_current", "portrait_sha256"}
                     if agent else set(ModelUpdate.model_fields) | {
                         "id", "revision", "created_at", "updated_at", "reference",
                         "provider_name", "media_initialized",
                     }) - {"expected_revision", "portrait"}
        if set(args.names) - available:
            raise _error("CONFIG_INVALID")
        if args.names:
            # 身份和版本始终返回，调用方可直接据此构造后续稀疏更新。
            selected = set(args.names) | {"id", "revision"}
            items = [{key: value for key, value in item.items() if key in selected}
                     for item in items]
        return {
            "target": args.target, "items": items, "total": total,
            "editable_fields": sorted(self._editable_catalog_fields(args.target)),
            "next_offset": (args.offset + len(items) if args.offset + len(items) < total else None),
        }

    async def _update_catalog(
        self, args: BotConfigUpdateArguments, context: ChatToolContext,
    ) -> dict:
        """复用目录自身的合并校验和版本锁，失败不产生部分字段写入。"""
        if not set(args.values) <= self._editable_catalog_fields(args.target):
            raise _error("CONFIG_INVALID")
        model = AgentUpdate if args.target == "agent_bot_agent" else ModelUpdate
        patch = model.model_validate({**args.values, "expected_revision": args.expected_revision})
        self._authorize(context)
        saved = await (
            self.agents.update_agent(args.id, patch) if args.target == "agent_bot_agent"
            else self.models.update_model(args.id, patch)
        )
        return {
            "target": args.target, "id": saved.id, "revision": saved.revision,
            "changed_fields": sorted(args.values),
            "message": "目录配置已保存，后续请求使用新配置。",
        }


async def bot_config_get(arguments: dict[str, object], context: ChatToolContext) -> dict:
    """只使用当前 QQ 会话绑定的配置工具适配器。"""
    if context.bot_config_tools is None:
        raise _error("CONFIG_UNAVAILABLE")
    return await context.bot_config_tools.get(arguments, context)


async def bot_config_update(arguments: dict[str, object], context: ChatToolContext) -> dict:
    """调用受控配置保存入口，不允许参数替换身份或配置后端。"""
    if context.bot_config_tools is None:
        raise _error("CONFIG_UNAVAILABLE")
    return await context.bot_config_tools.update(arguments, context)
