"""按入口绑定已授权工具，持有远端资源并在副作用前完整验证参数。"""

from contextlib import asynccontextmanager

from agent_bot.agent.contracts import TurnMessage
from agent_bot.agent.errors import AgentError
from agent_bot.agent.prompting import (
    BUILTIN_TOOL_GUIDANCE,
    MCP_CONTEXT_BOUNDARY,
    PLUGIN_CONTEXT_BOUNDARY,
)
from agent_bot.agent.tools.host_contracts import HOST_TOOLS
from agent_bot.agent.tools.knowledge import KnowledgeSearchTool
from agent_bot.agent.tools.local_media import validate_local_call
from agent_bot.agent.tools.materials import MaterialGetTool, MaterialSearchTool
from agent_bot.agent.tools.mcp_images import McpImageMaterials
from agent_bot.agent.tools.policy import ADMIN_MEDIA_TOOLS, CHAT_TOOLS, ToolPolicy
from agent_bot.agent.tools.public_http import PublicPageReader
from agent_bot.agent.tools.read_url import ReadUrlTool
from agent_bot.agent.tools.schema import ToolSchema
from agent_bot.plugins.catalog import BUILTIN_PLUGINS
from agent_bot.services.request_deadline import remaining_timeout


class BoundTools:
    """当前执行已选中的定义与处理器，调用方不能绕过预检。"""

    def __init__(
        self, definitions, handlers, warnings=(), *, context_messages: tuple[TurnMessage, ...] = (),
        local_validators=None, usage_prompts: tuple[str, ...] = (),
        usage_contexts: tuple[tuple[str, str], ...] = (),
    ):
        """定义与处理器共用授权快照，变化的主题资料单独放到本轮上下文尾部。"""
        self.definitions, self.handlers, self.warnings = definitions, handlers, warnings
        self.context_messages = context_messages
        self.local_validators = local_validators or {}
        self.usage_prompts = usage_prompts
        self.usage_contexts = usage_contexts

    def validate(self, call):
        """同步验证授权、通用 schema 和本地原参数，不触发网络或工具。"""
        definition = next((item for item in self.definitions if item.name == call.name), None)
        if definition is None or call.name not in self.handlers:
            raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
        ToolSchema.validate_arguments(definition, call.arguments)
        if definition.source == 'builtin':
            # 登记过的本地模型保留格式和跨字段约束，整批副作用前先验证。
            validate_local_call(call)
        if definition.source == "builtin" and definition.name == "knowledge_search":
            KnowledgeSearchTool.validate(call.arguments)
        if validator := self.local_validators.get(call.name):
            validator(call.arguments)
        if definition.source in {"chat", "media"}:
            validate_local_call(call)

    async def call(self, call):
        """单独调用也必须验证，整批执行会预先验证全部项目。"""
        self.validate(call)
        handler = self.handlers.get(call.name)
        if handler is None or not any(t.name == call.name for t in self.definitions):
            raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
        return await handler(call)


class ToolRuntime:
    """QQ 和管理入口使用各自媒体适配器，禁止混用身份。"""

    def __init__(self, connector, chat_bridge=None, reader=None, *, admin_media_tools=None,
                 job_tools=None, knowledge_store=None, material_store=None, media_store=None,
                 bilibili_tools=None, host_tools=None, sticker_tools=None, dsh_tools=None):
        """本地适配器引用当前运行时的客户端与任务存储。"""
        self.connector, self.chat_bridge = connector, chat_bridge
        self.reader = reader or PublicPageReader()
        self.admin_media_tools = admin_media_tools
        self.job_tools = job_tools
        self.knowledge_store = knowledge_store
        self.material_store = material_store
        self.media_store = media_store
        self.bilibili_tools = bilibili_tools
        self.sticker_tools = sticker_tools
        self.host_tools = host_tools
        self.dsh_tools = dsh_tools

    @asynccontextmanager
    async def open(self, snapshot, request, authority, *, media_scope=None, images=()):
        """工具遵循预设与入口授权交集，主人素材权限由真实令牌逐次验证。"""
        if request.tools == ():
            yield BoundTools((), {})
            return
        servers = snapshot.mcps
        if not {s.code for s in servers} <= set(authority.allowed_mcp_services):
            raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
        async with self.connector.open(
            servers, remaining=lambda: remaining_timeout(300),
            request_id=media_scope.execution_id if media_scope is not None else None,
        ) as remote:
            definitions, handlers = list(remote.tools), {t.name: remote.call for t in remote.tools}
            auth = authority.model_copy(
                update={
                    "allowed_tools": tuple(
                        dict.fromkeys((*authority.allowed_tools, *(t.name for t in remote.tools)))
                    )
                }
            )
            builtin_tools = [ReadUrlTool(self.reader)]
            local_validators = {}
            if authority.entry == "admin" and self.dsh_tools is not None and snapshot.agent:
                # 远程工具的发现不能替管理入口或命名角色授予本地 DSH 能力。
                for tool in self.dsh_tools.tools:
                    name = tool.definition.name
                    if name in authority.allowed_tools and name in snapshot.agent.tools:
                        builtin_tools.append(tool)
                        if hasattr(tool, "validate"):
                            local_validators[name] = tool.validate
            if self.knowledge_store is not None:
                builtin_tools.append(KnowledgeSearchTool(self.knowledge_store))
            if self.material_store is not None and media_scope is not None:

                async def material_library_access() -> bool:
                    """只信任当前执行的 QQ 令牌，不接受模型指定身份或借用其他会话。"""
                    if (authority.entry != "qq" or media_scope.owner.entry != "qq"
                            or self.chat_bridge is None or authority.chat_token is None):
                        return False
                    context = await self.chat_bridge.context(authority)
                    context.ensure_active()
                    if context.session_id != media_scope.owner.session_id:
                        raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
                    return context.material_library_access

                builtin_tools.append(MaterialSearchTool(
                    self.material_store, media_scope.owner, library_access=material_library_access,
                ))
                builtin_tools.append(MaterialGetTool(
                    self.material_store, media_scope, self.media_store,
                    library_access=material_library_access,
                ))
            for tool in builtin_tools:
                definitions.append(tool.definition)
                if tool.definition.name in handlers:
                    raise AgentError("AGENT_TOOL_NAME_CONFLICT", status_code=409)
                handlers[tool.definition.name] = tool.call
            if self.bilibili_tools is not None:
                session = self.bilibili_tools.bind(
                    request, authority, media_scope, self.media_store, self.chat_bridge,
                    material_store=self.material_store,
                )
                for definition in session.definitions:
                    if definition.name in handlers:
                        raise AgentError('AGENT_TOOL_NAME_CONFLICT', status_code=409)
                    definitions.append(definition)
                    handlers[definition.name] = session.call
            if self.sticker_tools is not None:
                # 表情原件只交给可信会话的附件投递，不加入聊天模型视觉输入。
                session = self.sticker_tools.bind(
                    request, authority, media_scope, self.media_store, self.chat_bridge,
                )
                for definition in session.definitions:
                    if definition.name in handlers:
                        raise AgentError("AGENT_TOOL_NAME_CONFLICT", status_code=409)
                    definitions.append(definition)
                    handlers[definition.name] = session.call
            if self.host_tools is not None:
                # 宿主工具单独绑定真实入口身份，仍由后续策略取 Agent 与入口授权交集。
                session = self.host_tools.bind(request, authority, self.chat_bridge)
                for definition in session.definitions:
                    if definition.name in handlers:
                        raise AgentError('AGENT_TOOL_NAME_CONFLICT', status_code=409)
                    definitions.append(definition)
                    handlers[definition.name] = session.call
            if authority.entry == "qq" and set(authority.allowed_tools) & CHAT_TOOLS:
                if self.chat_bridge is None:
                    raise AgentError("AGENT_CHAT_TOOLS_UNAVAILABLE", status_code=503)
                if set(authority.allowed_tools) & {"image_generate", "audio_generate"}:
                    # QQ 模型绑定与管理端使用同一 Agent 快照，工具输入没有模型选择权。
                    context = await self.chat_bridge.context(authority)
                    context.image_model = (f"model:{snapshot.agent.image_model_id}"
                                           if snapshot.agent and snapshot.agent.image_model_id
                                           else None)
                    context.audio_model = (f"model:{snapshot.agent.audio_model_id}"
                                           if snapshot.agent and snapshot.agent.audio_model_id
                                           else None)
                local = await self.chat_bridge.list_tools(authority)
                definitions.extend(local)

                async def invoke_chat(call):
                    """每次 QQ 调用重新验证会话令牌。"""
                    return await self.chat_bridge.call(call, authority)

                for tool in local:
                    if tool.name in handlers:
                        raise AgentError("AGENT_TOOL_NAME_CONFLICT", status_code=409)
                    handlers[tool.name] = invoke_chat
            if authority.entry == "qq" and "job" in authority.allowed_tools:
                if self.job_tools is None or self.chat_bridge is None:
                    raise AgentError("JOB_NOT_INITIALIZED", status_code=503)
                session = self.job_tools.bind(
                    snapshot, request, await self.chat_bridge.context(authority), authority
                )

                async def invoke_job(call):
                    """每次执行重新解析令牌并绑定身份，过期令牌不能沿用旧授权。"""
                    current = self.job_tools.bind(
                        snapshot, request, await self.chat_bridge.context(authority), authority
                    )
                    return await current.call(call)

                if "job" in handlers:
                    raise AgentError("AGENT_TOOL_NAME_CONFLICT", status_code=409)
                definitions.extend(session.definitions)
                handlers["job"] = invoke_job
            if authority.entry == "admin" and set(authority.allowed_tools) & ADMIN_MEDIA_TOOLS:
                if self.admin_media_tools is None or media_scope is None:
                    raise AgentError("MEDIA_NOT_READY", status_code=503)
                session = self.admin_media_tools.bind(
                    media_scope, images,
                    model=((f"model:{snapshot.agent.image_model_id}"
                            if snapshot.agent.image_model_id is not None else None)
                           if snapshot.agent else snapshot.resolved.model.reference),
                    audio_model=((f"model:{snapshot.agent.audio_model_id}"
                                  if snapshot.agent.audio_model_id is not None else None)
                                 if snapshot.agent else snapshot.resolved.model.reference),
                )
                definitions.extend(session.definitions)
                for tool in session.definitions:
                    if tool.name in handlers:
                        raise AgentError("AGENT_TOOL_NAME_CONFLICT", status_code=409)
                    handlers[tool.name] = session.call
            # 服务授权与白名单已在连接和发现阶段校验，无需再逐个写入 Agent 工具配置。
            configured = (
                tuple(dict.fromkeys((*snapshot.agent.tools, *(t.name for t in remote.tools))))
                if snapshot.agent else auth.allowed_tools
            )
            if snapshot.agent is None and self.host_tools is not None:
                # 主人入口有资格不等于默认授权本机操作；必须在命名 Agent 中显式勾选。
                configured = tuple(name for name in configured if name not in HOST_TOOLS)
            if remote.warnings and request.tools is None:
                unavailable = {w.service_code for w in remote.warnings}
                available = {t.name for t in definitions}
                omitted = {
                    name for s in servers if s.code in unavailable for name in s.allowed_tools
                }
                configured = tuple(
                    name
                    for name in configured
                    if name in available or (name not in omitted and "*" not in omitted)
                )
            selected = ToolPolicy.select(
                configured=configured,
                requested=request.tools,
                authority=auth,
                available=tuple(definitions),
            )
            if (authority.entry == "qq" and media_scope is not None
                    and any(tool.name == "material_get" and tool.source == "builtin"
                            for tool in selected)):

                async def ensure_image_material_access() -> None:
                    """登记前重新解析真实令牌，禁止跨入口、跨会话或过期请求留下截图。"""
                    if (media_scope.owner.entry != "qq" or self.chat_bridge is None
                            or authority.chat_token is None):
                        raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
                    context = await self.chat_bridge.context(authority)
                    context.ensure_active()
                    if context.session_id != media_scope.owner.session_id:
                        raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)

                image_materials = McpImageMaterials(
                    self.material_store, media_scope, ensure_access=ensure_image_material_access,
                )

                async def invoke_remote_with_materials(call):
                    """RPC 完成后在调用请求内登记，不在复用的 MCP 工作任务中捕获投递上下文。"""
                    result = await remote.call(call)
                    return await image_materials.register(result)

                for tool in selected:
                    if tool.source == "mcp":
                        handlers[tool.name] = invoke_remote_with_materials
            context_messages = ()
            if authority.entry == "qq" and any(tool.name == "memory" for tool in selected):
                context_messages = await self.chat_bridge.memory_context(authority)
            plugin_metadata = {plugin.metadata.id: plugin.metadata for plugin in BUILTIN_PLUGINS}
            plugin_tools = {}
            mcp_tools = {}
            builtin_tool_prompts = []
            builtin_tools_present = False
            for tool in selected:
                if tool.plugin_id:
                    plugin_tools.setdefault(tool.plugin_id, []).append(tool)
                elif tool.usage_group:
                    mcp_tools.setdefault(tool.usage_group, []).append(tool)
                else:
                    builtin_tools_present = True
                    if tool.usage_prompt.strip():
                        builtin_tool_prompts.append((tool.name, tool.usage_prompt.strip()))
            plugin_sections = tuple(
                f"## 插件：{plugin_metadata[plugin_id].name} ({plugin_id})\n\n"
                f"{PLUGIN_CONTEXT_BOUNDARY}\n\n"
                f"### 使用指导\n\n"
                f"{plugin_metadata[plugin_id].usage_prompt.strip()}\n\n"
                for plugin_id, tools in plugin_tools.items()
                if plugin_metadata[plugin_id].usage_prompt.strip()
            )
            plugin_usage_contexts = (
                (("plugins-context", "\n\n".join(plugin_sections)),)
                if plugin_sections else ()
            )
            mcp_metadata = {f"mcp:{server.code}": server for server in servers}
            mcp_prompt_contexts = dict(remote.prompt_contexts)
            mcp_sections = tuple(
                f"## MCP 服务：{mcp_metadata[group].name} ({mcp_metadata[group].code})\n\n"
                f"{MCP_CONTEXT_BOUNDARY}\n\n"
                + (
                    f"### MCP 原生 Prompt\n\n{mcp_prompt_contexts[group[4:]].strip()}\n\n"
                    if mcp_prompt_contexts.get(group[4:], "").strip() else ""
                )
                + (
                    f"\n\n### 宿主补充规则\n\n{mcp_metadata[group].usage_prompt.strip()}"
                    if mcp_metadata[group].usage_prompt.strip() else ""
                )
                for group in mcp_tools
                if group in mcp_metadata
                and (mcp_prompt_contexts.get(group[4:], "").strip()
                     or mcp_metadata[group].usage_prompt.strip())
            )
            mcp_usage_contexts = (
                (("mcp-context", "\n\n".join(mcp_sections)),)
                if mcp_sections else ()
            )
            builtin_usage_contexts = (
                (("builtin-tools-context", BUILTIN_TOOL_GUIDANCE),)
                if builtin_tools_present else ()
            )
            usage_contexts = plugin_usage_contexts + builtin_usage_contexts + mcp_usage_contexts
            usage_prompts = tuple(context[1] for context in usage_contexts)
            # 保留旧调用方读取单工具规则的兼容视图；实际 system prompt 只注入聚合上下文。
            usage_prompts += tuple(prompt for _, prompt in dict.fromkeys(builtin_tool_prompts))
            yield BoundTools(
                selected, handlers, remote.warnings, context_messages=context_messages,
                local_validators=local_validators, usage_prompts=usage_prompts,
                usage_contexts=usage_contexts,
            )
