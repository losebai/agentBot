"""QQBot 入口专属 Agent 工具名称和提示词映射。"""

from agent_bot.plugins.qqbot.prompts import USAGE_PROMPTS

QQBOT_TOOLS = frozenset(USAGE_PROMPTS)


def qqbot_tool_definitions():
    """组装 QQ 会话专属工具定义，执行处理器仍验证当前令牌。"""
    from agent_bot.services.bot_config_tools import (
        BotConfigGetArguments,
        BotConfigUpdateArguments,
        bot_config_get,
        bot_config_update,
    )
    from agent_bot.services.chat_tools import (
        ChatToolDefinition,
        MentionArguments,
        NarakaQueryArguments,
        NarakaSearchArguments,
        _mention_member,
        _naraka_query,
        _naraka_search,
    )
    from agent_bot.services.file_send import FileSendArguments, file_send

    return [
        ChatToolDefinition(
            name="bot_config_get",
            description=("QQ 会话可用，无需主人身份。查询机器人配置、字段用途和版本；"
                         "target 可选 settings、agent_bot_agent、agent_bot_ai_model；"
                         "目录可按 id 读取，返回记录 revision 和 editable_fields。"
                         "可按 names 或 query 筛选，用 offset 分页。密钥仅展示设置状态。"
                         "修改前先查询字段、只读状态和版本，不得猜测配置名称。"),
            input_schema=BotConfigGetArguments.model_json_schema(),
            handler=bot_config_get,
        ),
        ChatToolDefinition(
            name="bot_config_update",
            description=("仅机器人主人可用。按用户明确要求修改查询得到的可编辑非密钥配置，"
                         "target 与查询一致；目录必须传 id，expected_revision 用记录 revision。"
                         "values 只提交本次修改，expected_revision 使用最新查询版本；"
                         "静态字段还须 startup_revision。冲突后重新查询，不盲目覆盖。"
                         "保存不代表已经生效，需重启字段由用户手动重启后端。"),
            input_schema=BotConfigUpdateArguments.model_json_schema(),
            handler=bot_config_update,
        ),
        ChatToolDefinition(
            name="naraka_query",
            description=(
                "查询具体永劫无间角色的完整战绩详情，包括段位、评分、统计指标和最近对局。"
                "用户提供角色 ID 或昵称并询问战绩时必须使用本工具。"
            ),
            input_schema=NarakaQueryArguments.model_json_schema(),
            handler=_naraka_query,
        ),
        ChatToolDefinition(
            name="naraka_search",
            description=(
                "仅按昵称搜索永劫无间候选角色，最多返回 10 条；"
                "不能代替 naraka_query 查询具体角色的战绩。"
            ),
            input_schema=NarakaSearchArguments.model_json_schema(),
            handler=_naraka_search,
        ),
        ChatToolDefinition(
            name="mention_member",
            description=(
                "为最终回复登记当前 QQ 群的原生 @ 目标，工具本身不会发送消息。"
                "仅影响本轮回复；未来提醒用job的mentionTarget指定目标，"
                "不要为尚未到期的任务提前登记本轮@。"
                "目标可使用 QQ 号、群名片或昵称，也可以是当前消息发送者。"
                "用户使用他、她或刚才那位等指代时，先结合上下文确定真实QQ号或唯一姓名；"
                "无法唯一确定时在当前对话追问，不猜测目标或把指代词直接作为target。"
                "根据对话自主决定是否 @ 成员，无须用户每次明确要求。"
                "text 表达提醒意图，工具执行后仍必须返回完整的最终回复正文。"
                "网关把目标的原生 @ 与最终正文合并发送一次；不要用普通文本模拟 @。"
            ),
            input_schema=MentionArguments.model_json_schema(),
            handler=_mention_member,
        ),
        ChatToolDefinition(
            name="file_send",
            description=(
                "主动向当前QQ群或私聊发送文件，不必等正文超长。"
                "文本或代码使用name和content生成UTF-8文件；保留缩进和换行，最多16000字符。"
                "发送现有PDF、压缩包等原文件时，先用material_search查询真实ID，再传material_id；"
                "name可选，仅用于重命名。两种来源只能选一种，素材最大20MiB，沿用素材访问权限。"
                "不接受本地路径、URL或接收人。成功返回sent表示文件已上传，"
                "record_warning只表示发送后的记录保存有告警，不能因此声称上传失败或再次发文件。"
                "不要重复发送同一份文件；之后可以继续自然回复用户。"
            ),
            input_schema=FileSendArguments.model_json_schema(), handler=file_send,
        ),
    ]
