"""将图库绑定到真实 QQ 会话，聊天模型只选择元数据中的表情 ID。"""

from __future__ import annotations

import json

from agent_bot.agent.contracts import ToolDefinition, ToolResult
from agent_bot.agent.errors import AgentError
from agent_bot.agent.tools.local_media import project_local_schema, validate_local_call
from agent_bot.plugins.stickers.prompts import USAGE_PROMPTS
from agent_bot.plugins.stickers.tool_contracts import (
    STICKER_TOOLS,
    StickerSearchArguments,
    StickerSendArguments,
)

_DESCRIPTIONS = {
    "sticker_search": (
        "根据当前聊天语境、情绪和表达意图检索表情包。context写清楚本轮对话含义和语气，"
        "按语境匹配全库说明、情绪与场景，不需要标签。日常闲聊、接梗、调侃、撒娇、"
        "庆祝或安慰时主动考虑检索并搭配表情，无需用户明确要求发图。"
        "检索只返回已入库的真实ID、说明、情绪、适用场景及相关度。"
        "有贴切结果时继续调用sticker_send完成选图；没有合适表情返回空列表，不强行发送。"
        "自然语言回复不展示检索评分和内部ID。"
    ),
    "sticker_send": (
        "选择本请求sticker_search推荐的一张表情包，立即提交独立图片消息，保留原始动画。"
        "可以按聊天语气自主选图，无需用户确认；当前请求至多一张，可搭配简短自然文字。"
        "id必须来自本轮检索，不能凭空编造或传URL、路径。"
        "成功只表示图片已持久排队，不能声称对方已收到，也不需要等待或轮询。"
    ),
}

class StickerTools:
    """插件实时服务决定可用性，保存的Agent工具配置不能复活停用插件。"""

    def __init__(self, service_provider) -> None:
        """服务由宿主延迟提供，配置热刷新仍读取当前唯一图库。"""
        self.service_provider = service_provider

    @property
    def allowed_tools(self) -> frozenset[str]:
        """未启动插件时不向任何入口授予表情工具。"""
        return STICKER_TOOLS if self.service_provider() is not None else frozenset()

    def bind(self, request, authority, scope, media_store, bridge):
        """请求级选择状态不在不同会话或不同Agent执行间共享。"""
        return StickerToolSession(self, request, authority, scope, media_store, bridge)


class StickerToolSession:
    """搜索与发送共享本轮真实候选集合，并限制只能登记一张表情。"""

    def __init__(self, tools, request, authority, scope, media_store, bridge) -> None:
        """作用域、工具白名单和会话令牌均由入口提供，模型不能修改。"""
        self.tools, self.request, self.authority = tools, request, authority
        self.scope, self.media_store, self.bridge = scope, media_store, bridge
        self.selected: set[str] = set()
        self.sent_id: str | None = None
        models = {"sticker_search": StickerSearchArguments, "sticker_send": StickerSendArguments}
        self.definitions = tuple(ToolDefinition(
            name=name, source="builtin", description=_DESCRIPTIONS[name],
            plugin_id="stickers",
            usage_prompt=USAGE_PROMPTS[name],
            input_schema=project_local_schema(name, model.model_json_schema()),
        ) for name, model in models.items() if name in tools.allowed_tools)

    async def _authorize(self, name: str):
        """每次调用复核令牌、原始会话与白名单，不能借另一会话的图片权限。"""
        if (name not in self.authority.allowed_tools or name not in STICKER_TOOLS
                or (name == "sticker_send" and self.authority.entry != "qq")):
            raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
        if self.authority.entry == "qq":
            if self.bridge is None:
                raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
            context = await self.bridge.context(self.authority)
            context.ensure_active()
            if context.session_id != self.request.session_id or name not in context.allowed_tools:
                raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
        service = self.tools.service_provider()
        if service is None:
            raise AgentError("STICKER_DISABLED", status_code=503)
        return service

    async def call(self, call) -> ToolResult:
        """检索候选交由当前模型判断，发送请求独立进入持久队列。"""
        service = await self._authorize(call.name)
        validate_local_call(call)
        if call.name == "sticker_search":
            args = StickerSearchArguments.model_validate(call.arguments)
            value = await service.search(args.context, limit=args.limit,
                                         session_id=self.request.session_id)
            self.selected.update(match["sticker"]["id"] for match in value["matches"])
            # Agent 只需要语义候选；管理页的完整 StickerView 仍由服务接口返回。
            value = {"matches": [dict(match, sticker={
                key: match["sticker"][key] for key in (
                    "id", "name", "tags", "description", "emotion", "usage_hint",
                )
            }) for match in value["matches"]]}
            return ToolResult(call_id=call.call_id, name=call.name,
                              content=json.dumps(value, ensure_ascii=False))
        args = StickerSendArguments.model_validate(call.arguments)
        if args.id not in self.selected:
            raise AgentError("STICKER_NOT_SELECTED", status_code=403)
        if self.sent_id is not None:
            if self.sent_id != args.id:
                raise AgentError("STICKER_SEND_LIMIT", status_code=409)
            return ToolResult(call_id=call.call_id, name=call.name,
                              content='{"status":"already_registered"}')
        item = await service.store.get(args.id)
        if not item.enabled:
            raise AgentError("STICKER_UNAVAILABLE", status_code=409)
        await self._authorize(call.name)
        context = await self.bridge.context(self.authority)
        if context.sticker_submitter is None:
            raise AgentError("STICKER_SEND_UNAVAILABLE", status_code=503)
        await context.sticker_submitter(item.id, None)
        self.sent_id = args.id
        return ToolResult(
            call_id=call.call_id, name=call.name,
            content=json.dumps({"id": item.id, "name": item.name,
                                "status": "registered_for_delivery"}, ensure_ascii=False),
        )
