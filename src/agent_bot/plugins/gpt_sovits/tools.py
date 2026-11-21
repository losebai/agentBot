"""GPT-SoVITS 插件提供给 Agent 的工具名称。"""

from agent_bot.plugins.gpt_sovits.prompts import USAGE_PROMPTS

GPT_SOVITS_TOOLS = frozenset(USAGE_PROMPTS)

ADMIN_DESCRIPTION = "使用固定 GPT-SoVITS 音色合成回复正文并保存语音附件，每次请求最多一次。"


def gpt_sovits_tool_definitions():
    """组合 QQ 会话中固定音色语音生成工具。"""
    from agent_bot.services.chat_tools import (
        ChatToolDefinition,
        TtsGenerateArguments,
        _tts_generate,
    )

    return [ChatToolDefinition(
        name="tts_generate",
        description=(
            "使用管理员配置的本地 GPT-SoVITS 音色把文本合成为语音文件；"
            "你可以根据对话内容、语气和表达效果自由选择用文字还是语音回复。"
            "闲聊、问候、安慰、讲述等场景也可以主动发语音，无须用户明确要求、"
            "特定关键词或事先征求同意，也不用解释为什么选择语音。"
            "用户明确要求文字或拒绝语音时不要调用。单次请求最多生成一条语音。"
            "成功生成后由网关发送语音，不再额外发送主请求正文。"
            "text 必须传入完整的可朗读回复正文，"
            "不要包含括号语气说明或表情；应通过自然措辞、语气词和标点表达语气。"
        ),
        input_schema=TtsGenerateArguments.model_json_schema(),
        handler=_tts_generate,
    )]
