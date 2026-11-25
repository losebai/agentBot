"""Agent 目录事务与包含模型媒体能力的不可变执行快照。"""

from datetime import datetime, timezone

from agent_bot.agent.catalog_rows import CREATE, RELATIONS, VIEW, decode, encode
from agent_bot.agent.contracts import (
    AgentReadiness,
    AgentRequest,
    AgentSnapshot,
    RunStart,
    StepWrite,
)
from agent_bot.agent.errors import AgentError
from agent_bot.agent.persona import compose_system_prompt
from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.contracts import CatalogPage, ResolvedModel
from agent_bot.ai.database import AiDatabase, page_limit, query, sql_columns
from agent_bot.ai.errors import AiError
from agent_bot.credential_values import row_values, write_credential


class AgentCatalog(AiDatabase):
    """集中管理 Agent 配置、关联关系和同事务读取快照。"""
    def _get(self, connection, kind, id):
        row = query(
            connection, f"SELECT * FROM agent_bot_{kind} WHERE id=%s FOR UPDATE", (id,), one=True
        )
        if row is None:
            raise AgentError("AGENT_CONFIG_NOT_FOUND", status_code=404)
        values = decode(row)
        if kind == "agent":
            for field, related in RELATIONS.items():
                values[field] = tuple(
                    r[f"{related}_id"]
                    for r in query(
                        connection,
                        f"SELECT {related}_id FROM agent_bot_agent_{related} "
                        f"WHERE agent_id=%s ORDER BY {related}_id",
                        (id,),
                    )
                )
            portrait = query(connection, "SELECT sha256 FROM agent_bot_agent_portrait "
                             "WHERE agent_id=%s", (id,), one=True)
            values["portrait_sha256"] = portrait["sha256"] if portrait else None
        return VIEW[kind].model_validate(row_values(values, VIEW[kind]))

    def _relations(self, connection, id, values):
        for field, related in RELATIONS.items():
            ids = values.pop(field)
            for related_id in ids:
                self._get(connection, related, related_id)
            with connection.cursor() as cursor:
                cursor.execute(f"DELETE FROM agent_bot_agent_{related} WHERE agent_id=%s", (id,))
                for related_id in ids:
                    cursor.execute(
                        f"INSERT INTO agent_bot_agent_{related} "
                        f"(agent_id,{related}_id) VALUES (%s,%s)",
                        (id, related_id),
                    )

    def _save_portrait(self, connection, id, upload):
        """图片替换与角色写入使用同一事务，失败回滚并保留旧图。"""
        raw, digest = upload.decode() if upload else (None, None)
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM agent_bot_agent_portrait WHERE agent_id=%s", (id,))
            if upload:
                cursor.execute("INSERT INTO agent_bot_agent_portrait "
                               "(agent_id,mime_type,image_data,sha256,updated_at) "
                               "VALUES (%s,%s,%s,%s,%s)",
                               (id, upload.mime_type, raw, digest,
                                datetime.now(timezone.utc).replace(tzinfo=None)))

    async def _create(self, kind, body):
        """保存目录并校验所有模型引用，图片专用路由需要显式识图能力。"""
        def write(connection):
            """所有引用和关联在同一事务验证，失败回滚整个创建。"""
            values = body.model_dump()
            if kind == "mcp":
                write_credential(values, body)
            relations = {k: values.pop(k) for k in RELATIONS} if kind == "agent" else {}
            if kind == "agent":
                self._validate_models(connection, values)
            stamp = datetime.now(timezone.utc).replace(tzinfo=None)
            values.update(revision=1, created_at=stamp, updated_at=stamp)
            values = encode(values)
            with connection.cursor() as cursor:
                cursor.execute(
                    f"INSERT INTO agent_bot_{kind} ({','.join(values)}) "
                    f"VALUES ({','.join(['%s'] * len(values))})",
                    tuple(values.values()),
                )
                id = cursor.lastrowid
            if kind == "agent":
                self._relations(connection, id, relations)
                if body.portrait:
                    self._save_portrait(connection, id, body.portrait)
            return self._get(connection, kind, id)

        return await self.run(write, write=True)

    async def _update(self, kind, id, patch):
        """合并省略及清空字段后一次校验，版本冲突不产生部分路由修改。"""
        changes = patch.model_dump(exclude_unset=True, exclude={"expected_revision", "portrait"})
        portrait_changed = kind == "agent" and "portrait" in patch.model_fields_set
        if not changes and not portrait_changed:
            raise AgentError("AGENT_EMPTY_PATCH", status_code=422)

        def write(connection):
            """合并后的模型路由与关联共同使用乐观锁版本。"""
            old = self._get(connection, kind, id)
            if old.revision != patch.expected_revision:
                raise AgentError("AGENT_CONFIG_CONFLICT", status_code=409)
            values = (
                CREATE[kind]
                .model_validate(
                    {
                        **old.model_dump(include=set(CREATE[kind].model_fields)),
                        **changes,
                    }
                )
                .model_dump()
            )
            if kind == "agent":
                self._validate_models(connection, values)
                self._relations(connection, id, values)
            if kind == "mcp":
                write_credential(values, patch, old)
            values["updated_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
            values = encode(values)
            with connection.cursor() as cursor:
                cursor.execute(
                    f"UPDATE agent_bot_{kind} SET "
                    + ",".join(f"{key}=%s" for key in values)
                    + ",revision=revision+1 WHERE id=%s AND revision=%s",
                    (*values.values(), id, patch.expected_revision),
                )
            if portrait_changed:
                self._save_portrait(connection, id, patch.portrait)
            return self._get(connection, kind, id)

        return await self.run(write, write=True)

    async def portrait_content(self, id):
        """按已认证角色身份读取图片，图片字节不进入目录、提示词或执行快照。"""
        def read(connection):
            """角色存在性和图片在同一事务读取。"""
            self._get(connection, "agent", id)
            row = query(connection, "SELECT mime_type,image_data,sha256 "
                        "FROM agent_bot_agent_portrait WHERE agent_id=%s", (id,), one=True)
            if row is None:
                raise AgentError("AGENT_CONFIG_NOT_FOUND", status_code=404)
            return row
        return await self.run(read)

    def _validate_models(self, connection, values: dict) -> None:
        """显式验证识图、图片生成和语音生成模型能力，不借用聊天模型。"""
        for field in ("model_id", "vision_model_id", "fallback_model_id",
                      "image_model_id", "audio_model_id"):
            if values[field] is not None:
                model = AiCatalog._get(self, connection, "model", values[field], lock=True)
                if field == "vision_model_id" and not model.media.vision_enabled:
                    raise AgentError("MEDIA_VISION_UNSUPPORTED", status_code=422)
                if field == "image_model_id" and (
                    not model.media_initialized or model.media.image_api_profile == "none"
                ):
                    raise AgentError("MEDIA_IMAGE_UNSUPPORTED", status_code=422)
                if field == "audio_model_id" and (
                    not model.media_initialized or not model.media.audio_chat_enabled
                ):
                    raise AgentError("MEDIA_AUDIO_UNSUPPORTED", status_code=422)

    async def _delete(self, kind, id, revision):
        def write(connection):
            old = self._get(connection, kind, id)
            if old.enabled or old.revision != revision:
                raise AgentError("AGENT_CONFIG_CONFLICT", status_code=409)
            if kind != "agent" and query(
                connection,
                f"SELECT agent_id FROM agent_bot_agent_{kind} WHERE {kind}_id=%s LIMIT 1",
                (id,),
                one=True,
            ):
                raise AgentError("AGENT_CONFIG_IN_USE", status_code=409)
            with connection.cursor() as cursor:
                cursor.execute(f"DELETE FROM agent_bot_{kind} WHERE id=%s", (id,))

        await self.run(write, write=True)

    async def _list(self, kind, limit, cursor, page=None):
        """管理页使用页码，选择器保留稳定游标；两种参数不能混用。"""
        page_limit(limit)
        if page is not None and (isinstance(page, bool) or page < 1 or cursor is not None):
            raise AgentError("AGENT_INVALID_PAGE", status_code=422)
        if cursor is not None and (
            not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 20
        ):
            raise AgentError("AGENT_INVALID_PAGE", status_code=422)
        after = int(cursor or 0)

        def read(connection):
            total = query(
                connection, f"SELECT COUNT(*) AS total FROM agent_bot_{kind}", one=True
            )["total"]
            rows = query(connection,
                f"SELECT id FROM agent_bot_{kind} "
                + ("ORDER BY id LIMIT %s OFFSET %s" if page is not None
                   else "WHERE id>%s ORDER BY id LIMIT %s"),
                (limit + 1, (page - 1) * limit) if page is not None else (after, limit + 1),
            )
            return CatalogPage[VIEW[kind]](
                items=[self._get(connection, kind, r["id"]) for r in rows[:limit]],
                next_cursor=str(rows[limit - 1]["id"]) if len(rows) > limit else None,
                total=total,
            )

        return await self.run(read)

    async def create_agent(self, data):
        return await self._create("agent", data)

    async def update_agent(self, id, patch):
        return await self._update("agent", id, patch)

    async def delete_agent(self, id, expected_revision):
        return await self._delete("agent", id, expected_revision)

    async def get_agent(self, id):
        return await self.run(lambda c: self._get(c, "agent", id))

    async def model_reference(self, code: str | None, *, vision: bool = False) -> str:
        """按已选择角色读取模型绑定；未选角色或缺少视觉模型时明确拒绝。"""
        if not code:
            raise AgentError("AGENT_REQUIRED", status_code=422)

        def read(connection):
            """仅查询当前绑定，不隐式选择其他角色、模型或供应商。"""
            agent = query(connection, "SELECT model_id,vision_model_id,enabled "
                          "FROM agent_bot_agent WHERE code=%s", (code,), one=True)
            if agent is None:
                raise AgentError("AGENT_CONFIG_NOT_FOUND", status_code=404)
            if not agent["enabled"]:
                raise AgentError("AGENT_CONFIG_DISABLED", status_code=409)
            model_id = agent["vision_model_id"] if vision else agent["model_id"]
            if model_id is None:
                raise AgentError("AGENT_VISION_MODEL_REQUIRED", status_code=422)
            return f"model:{model_id}"

        return await self.run(read)

    async def list_agents(self, *, limit=10, cursor=None, preferred_code=None, page=None):
        """实际启用预设置顶，游标固定已显示的置顶身份，保持其他角色分页完整且顺序稳定。"""
        if page is not None:
            return await self._agent_page(limit, cursor, page, preferred_code)
        if cursor is not None and not cursor.startswith("p:"):
            # 已开始的旧数字游标继续原顺序，不能在中途切换排序而遗漏角色。
            return await self._list("agent", limit, cursor)
        if cursor is None and not preferred_code:
            return await self._list("agent", limit, cursor)
        page_limit(limit)
        pinned_id, after = 0, 0
        if cursor is not None:
            parts = cursor.split(":")
            if (len(parts) != 3 or parts[0] != "p"
                    or any(not value.isascii() or not value.isdecimal() or len(value) > 20
                           for value in parts[1:]) or int(parts[1]) == 0):
                raise AgentError("AGENT_INVALID_PAGE", status_code=422)
            pinned_id, after = int(parts[1]), int(parts[2])

        def read(connection):
            """置顶与其余角色同事务读取；后续页排除已显示的置顶项，不改变单页条数。"""
            total = query(
                connection, "SELECT COUNT(*) AS total FROM agent_bot_agent", one=True
            )["total"]
            pinned = pinned_id
            if cursor is None:
                row = query(connection, "SELECT id FROM agent_bot_agent "
                            "WHERE code=%s AND enabled=1", (preferred_code,), one=True)
                pinned = row["id"] if row is not None else 0
            include_pinned = cursor is None and bool(pinned)
            remaining = limit - int(include_pinned)
            rows = query(connection, "SELECT id FROM agent_bot_agent "
                         "WHERE id>%s AND id<>%s ORDER BY id LIMIT %s",
                         (after, pinned, remaining + 1))
            items = [self._get(connection, "agent", pinned)] if include_pinned else []
            items.extend(self._get(connection, "agent", row["id"]) for row in rows[:remaining])
            next_cursor = None
            if len(rows) > remaining:
                last = rows[remaining - 1]["id"] if remaining else after
                next_cursor = f"p:{pinned}:{last}" if pinned else str(last)
            return CatalogPage[VIEW["agent"]](
                items=items, next_cursor=next_cursor, total=total
            )

        return await self.run(read)

    async def _agent_page(self, limit, cursor, page, preferred_code):
        """先按实际运行身份排序，再按创建时间与身份分页，避免仅在当前页置顶。"""
        page_limit(limit)
        if isinstance(page, bool) or page < 1 or cursor is not None:
            raise AgentError("AGENT_INVALID_PAGE", status_code=422)

        def read(connection):
            """同事务确定运行身份、排序和使用标记；启用其他角色不表示切换运行配置。"""
            total = query(
                connection, "SELECT COUNT(*) AS total FROM agent_bot_agent", one=True
            )["total"]
            row = query(connection, "SELECT id FROM agent_bot_agent "
                        "WHERE code=%s AND enabled=1", (preferred_code,), one=True)
            current_id = row["id"] if row else 0
            rows = query(connection, "SELECT id FROM agent_bot_agent "
                         "ORDER BY CASE WHEN id=%s THEN 0 ELSE 1 END, created_at, id "
                         "LIMIT %s OFFSET %s", (current_id, limit + 1, (page - 1) * limit))
            items = [self._get(connection, "agent", row["id"]).model_copy(
                update={"is_current": row["id"] == current_id}
            ) for row in rows[:limit]]
            return CatalogPage[VIEW["agent"]](
                items=items, total=total,
                next_cursor=str(rows[limit - 1]["id"]) if len(rows) > limit else None,
            )

        return await self.run(read)

    async def create_skill(self, data):
        return await self._create("skill", data)

    async def update_skill(self, id, patch):
        return await self._update("skill", id, patch)

    async def delete_skill(self, id, expected_revision):
        return await self._delete("skill", id, expected_revision)

    async def get_skill(self, id):
        return await self.run(lambda c: self._get(c, "skill", id))

    async def list_skills(self, *, limit=10, cursor=None, page=None):
        return await self._list("skill", limit, cursor, page)

    async def create_mcp(self, data):
        return await self._create("mcp", data)

    async def update_mcp(self, id, patch):
        return await self._update("mcp", id, patch)

    async def delete_mcp(self, id, expected_revision):
        return await self._delete("mcp", id, expected_revision)

    async def get_mcp(self, id):
        return await self.run(lambda c: self._get(c, "mcp", id))

    async def list_mcps(self, *, limit=10, cursor=None, page=None):
        return await self._list("mcp", limit, cursor, page)

    async def get_agent_name(self, code: str | None) -> str:
        """实时读取启用 Agent 的名称，未选择或不可用时明确拒绝。"""
        if not code:
            raise AgentError("AGENT_REQUIRED", status_code=422)
        return await self.run(lambda connection: self._by_code(connection, "agent", code).name)

    async def get_system_prompt(self, code: str) -> str:
        """系统调用组合当前启用 Agent 的角色与人格，不加载模型、技能或工具。"""
        def read(connection):
            """每次读取最新已提交配置；禁用或不存在的 Agent 必须明确拒绝。"""
            row = query(connection, "SELECT system_prompt,personality_prompt,enabled "
                        "FROM agent_bot_agent "
                        "WHERE code=%s", (code,), one=True)
            if row is None:
                raise AgentError("AGENT_CONFIG_NOT_FOUND", status_code=404)
            if not row["enabled"]:
                raise AgentError("AGENT_CONFIG_DISABLED", status_code=409)
            return compose_system_prompt(row["system_prompt"], row["personality_prompt"])

        return await self.run(read)

    async def decision_mcp(self, code):
        """只解析已启用的固定决策服务，白名单收紧为 laya_predict。"""
        def read(connection):
            """目录代码来自服务器配置，查询参数不包含模型提供的地址。"""
            server = self._by_code(connection, "mcp", code)
            if server.category != "general" or not (
                {"laya_predict", "*"} & set(server.allowed_tools)
            ):
                raise AgentError("AUTO_SPEAK_TOOL_UNAVAILABLE", status_code=503)
            return server.model_copy(update={"allowed_tools": ("laya_predict",), "required": True})
        return await self.run(read)

    def _by_code(self, connection, kind, code):
        row = query(connection, f"SELECT id FROM agent_bot_{kind} WHERE code=%s", (code,), one=True)
        if row is None:
            raise AgentError("AGENT_CONFIG_NOT_FOUND", status_code=404)
        item = self._get(connection, kind, row["id"])
        if not item.enabled:
            raise AgentError("AGENT_CONFIG_DISABLED", status_code=409)
        return item

    async def snapshot(self, request: AgentRequest) -> AgentSnapshot:
        """固定模型及显式关联的 MCP 快照，不按服务分类隐式选取搜索后端。"""

        def read(connection):
            """一致性读取不持有行锁，避免与目录配置写入形成反向锁序。"""
            agent = (
                self._by_code(connection, "agent", request.agent_code)
                if request.agent_code
                else None
            )
            if agent:
                has_images = bool(
                    request.image_urls or request.attachment_ids or request.image_material_ids
                )
                if has_images and agent.vision_model_id is None:
                    raise AgentError("AGENT_VISION_MODEL_REQUIRED", status_code=422)
                model_id = agent.vision_model_id if has_images else None
                model = AiCatalog._get(self, connection, "model", model_id or agent.model_id)
            else:
                # 直接调用与普通文本使用同一身份规则，并保留本事务的模型快照。
                try:
                    model = AiCatalog._model_by_reference(connection, request.model)
                except AiError as error:
                    if error.code == "AI_MODEL_NOT_FOUND":
                        raise AgentError("AGENT_MODEL_UNAVAILABLE", status_code=400) from error
                    raise
            provider = AiCatalog._get(self, connection, "provider", model.provider_id)
            vision = None
            if agent and agent.vision_model_id:
                vision_model = (
                    model if agent.vision_model_id == model.id
                    else AiCatalog._get(self, connection, "model", agent.vision_model_id)
                )
                vision_provider = (
                    provider if vision_model.provider_id == provider.id
                    else AiCatalog._get(self, connection, "provider", vision_model.provider_id)
                )
                vision = ResolvedModel(model=vision_model, provider=vision_provider)
            if (not model.enabled or not provider.enabled) and not (
                agent and agent.fallback_model_id
            ):
                raise AgentError("AGENT_MODEL_UNAVAILABLE", status_code=400)
            fallback = None
            if agent and agent.fallback_model_id and agent.fallback_model_id != model.id:
                backup = AiCatalog._get(self, connection, "model", agent.fallback_model_id)
                backup_provider = AiCatalog._get(self, connection, "provider", backup.provider_id)
                fallback = ResolvedModel(model=backup, provider=backup_provider)
            skills = (
                tuple(self._get(connection, "skill", id) for id in agent.skill_ids) if agent else ()
            )
            mcps = tuple(self._get(connection, "mcp", id) for id in agent.mcp_ids) if agent else ()
            if request.mcp_services is not None:
                if agent and not set(request.mcp_services) <= {m.code for m in mcps}:
                    raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
                mcps = tuple(
                    self._by_code(connection, "mcp", code) for code in request.mcp_services
                )
            if any(not item.enabled for item in (*skills, *mcps)):
                raise AgentError("AGENT_CONFIG_DISABLED", status_code=409)
            revisions = {f"skill:{s.id}": s.revision for s in skills}
            revisions.update({f"mcp:{m.id}": m.revision for m in mcps})
            revisions.update(
                {f"model:{model.id}": model.revision, f"provider:{provider.id}": provider.revision}
            )
            if agent:
                revisions[f"agent:{agent.id}"] = agent.revision
            if fallback:
                revisions[f"model:{fallback.model.id}"] = fallback.model.revision
                revisions[f"provider:{fallback.provider.id}"] = fallback.provider.revision
            if vision:
                revisions[f"model:{vision.model.id}"] = vision.model.revision
                revisions[f"provider:{vision.provider.id}"] = vision.provider.revision
            return AgentSnapshot(
                agent=agent,
                skills=skills,
                mcps=mcps,
                resolved=ResolvedModel(model=model, provider=provider),
                vision=vision,
                fallback=fallback,
                revisions=revisions,
            )

        return await self.run(read)

    async def readiness(self, agent_code=None):
        """引用列名检查本地目录及记录表，不为健康探测调用外部模型。"""
        try:

            def check(connection):
                """检查必需结构；附件和统一记录请求快照不要求新增历史表列。"""
                for kind, view in VIEW.items():
                    fields = (set(view.model_fields) - {*RELATIONS}
                              - {"is_current", "portrait", "portrait_sha256"})
                    query(
                        connection,
                        f"SELECT {sql_columns(sorted(fields))} FROM agent_bot_{kind} LIMIT 0",
                    )
                for kind in ("skill", "mcp"):
                    query(
                        connection, f"SELECT agent_id,{kind}_id FROM agent_bot_agent_{kind} LIMIT 0"
                    )
                run_fields = set(RunStart.model_fields) - {"attachments", "request_context"}
                query(
                    connection,
                    f"SELECT {sql_columns(run_fields)} "
                    "FROM agent_bot_agent_run LIMIT 0",
                )
                query(
                    connection,
                    f"SELECT {sql_columns(StepWrite.model_fields)} "
                    "FROM agent_bot_agent_step LIMIT 0",
                )

            await self.run(check)
            if agent_code:
                await self.snapshot(
                    AgentRequest(
                        agent_code=agent_code,
                        prompt="readiness",
                        session_id="readiness",
                        request_id="readiness",
                    )
                )
            return AgentReadiness(
                initialized=True, agent_available=bool(agent_code), model_available=bool(agent_code)
            )
        except AiError as error:
            return AgentReadiness(initialized=error.code != "AI_NOT_INITIALIZED", code=error.code)
