"""在调用模型前提供配置允许的联网能力并选择已授权本地工具。"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from agent_bot.agent.tools.host_contracts import HOST_TOOLS
from agent_bot.models import ChatToolName
from agent_bot.plugins.bilibili.contracts import BILIBILI_TOOLS
from agent_bot.plugins.stickers.tool_contracts import STICKER_TOOLS

_NARAKA_REQUEST = re.compile(r"永劫|战绩|段位|角色\s*ID|玩家|naraka", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ChatRoute:
    """经过本地选择和授权交集后的单次聊天能力。"""

    chat_tools: tuple[ChatToolName, ...]
    web_search: bool


class ChatRouteSelector:
    """保留已授权的本地工具，联网能力仅由配置开关控制。"""

    def select(
        self,
        prompt: str,
        *,
        available_tools: Sequence[ChatToolName] = (),
        web_search_enabled: bool = True,
    ) -> ChatRoute:
        """搜索、媒体、配置、宿主和插件工具交由模型选择，入口授权仍由执行层校验。"""

        text = unicodedata.normalize("NFKC", prompt).strip()[:20_000]
        selected: set[ChatToolName] = set()
        if _NARAKA_REQUEST.search(text):
            selected.update(("naraka_query", "naraka_search"))
        selected.update(
            (
                "bot_config_get", "bot_config_update",
                "memory",
                "job",
                "soloncode",
                "mention_member",
                "file_send",
                "image_generate", "audio_generate",
                "local_workflow_list",
                "local_workflow_generate_image", "local_workflow_generate_video",
                "local_workflow_tasks",
                "local_workflow_cancel",
                "tts_generate",
            )
        )
        # B站工具由插件生命周期和会话授权提供，不能被旧的固定工具名单提前过滤。
        selected.update(BILIBILI_TOOLS)
        selected.update(STICKER_TOOLS)
        # 仅保留入口已批准的宿主能力，定义由 HostTools 提供而非 Chat MCP 注册表。
        selected.update(HOST_TOOLS)
        tools = tuple(tool for tool in dict.fromkeys(available_tools) if tool in selected)
        return ChatRoute(chat_tools=tools, web_search=web_search_enabled)
