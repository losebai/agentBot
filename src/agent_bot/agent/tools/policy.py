"""按调用入口求配置能力与授权的交集，区分 QQ 交互与本地内置能力。"""

from agent_bot.agent.errors import AgentError
from agent_bot.agent.tools.schema import ToolSchema

ADMIN_MEDIA_TOOLS = frozenset(
    {
        "image_generate",
    "audio_generate",
        "local_workflow_list",
        "local_workflow_generate_image",
        "local_workflow_generate_video",
        "tts_generate",
    }
)
QQ_ONLY_TOOLS = frozenset(
    {
        "file_send",
        "bot_config_get",
        "bot_config_update",
        "naraka_query",
        "naraka_search",
        "mention_member",
    }
)
MEDIA_TOOLS = ADMIN_MEDIA_TOOLS | {"local_workflow_tasks", "local_workflow_cancel"}
# Chat MCP 仍是 QQ 会话的承载协议；这不改变工具在 Agent 中属于 builtin 的来源分类。
# Job 由本地 JobTools 直接绑定，不通过 ChatToolBridge 暴露。
BUILTIN_TOOLS = frozenset(
    {
        "memory",
        "image_generate",
    "audio_generate",
        "local_workflow_list",
        "local_workflow_generate_image",
        "local_workflow_generate_video",
        "local_workflow_tasks",
        "local_workflow_cancel",
        "tts_generate",
        "job",
    }
)
# 工作流插件边界统一使用该集合，避免列表、生成和任务管理漏掉任一入口。
WORKFLOW_TOOLS = frozenset(
    {
        "local_workflow_list",
        "local_workflow_generate_image",
        "local_workflow_generate_video",
        "local_workflow_tasks",
        "local_workflow_cancel",
    }
)
CHAT_TOOLS = QQ_ONLY_TOOLS | (BUILTIN_TOOLS - {"job"})
LEGACY_TOOLS = frozenset({"soloncode"})


class ToolPolicy:
    """根据入口、请求和配置快照收紧工具授权，禁止跨入口使用能力。"""
    @staticmethod
    def select(*, configured, requested, authority, available):
        """管理端排除 QQ 桥接工具，共享内置能力仍须显式授权。"""
        by_name = {item.name: item for item in available}
        if len(by_name) != len(available):
            raise AgentError("AGENT_TOOL_NAME_CONFLICT", status_code=409)
        allowed = set(configured) & set(authority.allowed_tools)
        if authority.entry == "admin":
            # 管理聊天没有 QQ 发送目标，图库图片只允许真实 QQ 会话发送。
            allowed.discard("sticker_send")
            allowed -= QQ_ONLY_TOOLS
            # ChatToolBridge 代表带令牌的 QQ 会话；管理端不能因为工具名相同
            # 而伪造该会话。真正的本地适配器使用 builtin/media 来源。
            allowed -= {
                name for name in allowed
                if by_name.get(name) is not None and by_name[name].source == "chat"
            }
        selected = allowed if requested is None else set(requested)
        if not selected <= allowed:
            raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
        if not selected <= by_name.keys():
            raise AgentError("AGENT_TOOL_UNAVAILABLE", status_code=503)
        result = tuple(by_name[name] for name in sorted(selected))
        for tool in result:
            ToolSchema.validate_definition(tool)
        return result
