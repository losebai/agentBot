"""表情包插件注入 Agent 系统提示词的使用规则。"""

PLUGIN_USAGE_PROMPT = (
    "轻松闲聊、接梗、调侃、撒娇、庆祝或安慰时，主动考虑用已授权的表情包工具按语境选图，"
    "无需等待用户明确要求；没有贴切表情或未授权发送时正常回复，不强行配图。"
)

USAGE_PROMPTS = {
    "sticker_search": (
        "用户明确要表情包时优先使用 sticker_search 检索。"
        "context 写清想表达的情绪与语气，不猜测标签。只有当前请求同时授权 sticker_send 时，"
        "才在有贴切候选后继续登记发送；没有合适候选或检索失败时正常回复，不强行配图。"
    ),
    "sticker_send": (
        "sticker_send 只能登记本轮 sticker_search 返回的一张表情，每轮最多一张；"
        "不传路径、URL 或猜测的 ID，不编造发送成功。"
    ),
}
