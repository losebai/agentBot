"""QQBot 入口工具注入 Agent 系统提示词的使用规则。"""

PLUGIN_USAGE_PROMPT = (
    "QQ 聊天中需要读取真实平台信息或执行当前会话动作时，主动使用本轮已授权的 QQBot 工具；\n"
    "只按实际提供的工具行动，不猜测成员、配置或平台状态，不代替未授权的操作。\n\n"
    "### QQ 提醒规则\n"
    "- `mention_member` 只登记最终回复的原生 @ 目标，不会直接发送消息，最终回复由网关统一投递。\n"
    "- 历史中的 `[AT QQ号]` 是原生 @ 的内部记录格式，不是回复模板，不得照抄到正文。\n"
    "- 需要为本轮回复新选择群提醒目标时只使用已授权的 `mention_member`，\n"
    "  不自行编写 AT 标记或伪造提醒。\n"
    "- 定时任务已绑定的 @ 由宿主附加，遵循宿主投递说明；\n"
    "  本轮无需用 `mention_member` 重复登记。\n"
    "- `mention_member` 必须使用真实工具调用；正文只写回复内容，\n"
    "  不得用 `[mention_member ...]` 或 `[/mention_member]` 标签包裹正文。"
)

USAGE_PROMPTS = {
    "bot_config_get": (
        "需要查询机器人配置时使用 bot_config_get，先读取真实字段和 revision，"
        "不猜测配置名称或密钥内容。"
    ),
    "bot_config_update": (
        "修改机器人配置前先用 bot_config_get 确认字段、权限和最新 revision；"
        "只提交本次明确修改的值。"
        "保存成功不代表已经生效，需重启的字段由用户手动重启后端。"
    ),
    "mention_member": (
        "需要提醒群成员时使用 mention_member 登记真实 QQ 目标；"
        "无法唯一确定目标时先追问，不能猜测或手写 @ 标记。"
    ),
    "file_send": (
        "用户要求发送文件时使用 file_send；文件素材先取得真实素材 ID，不传本地路径或远程 URL。"
        "返回 sent 表示文件已上传；记录告警不能据此断定上传失败或重复发送。"
    ),
    "naraka_search": (
        "只知道永劫角色昵称时先用 naraka_search 获取候选，不把候选搜索结果当作完整战绩。"
    ),
    "naraka_query": (
        "用户询问具体永劫角色战绩时使用 naraka_query，依据真实角色 ID 或已确认的唯一候选回答。"
    ),
}
