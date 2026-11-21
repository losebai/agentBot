"""GPT-SoVITS 插件注入 Agent 系统提示词的使用规则。"""

PLUGIN_USAGE_PROMPT = (
    "可以根据对话内容、语气和表达效果选择文字或 GPT-SoVITS 语音回复。"
    "用户明确要求文字或拒绝语音时不要调用。"
)

USAGE_PROMPTS = {
    "tts_generate": (
        "每次请求最多生成一条语音。"
        "生成成功后以当前入口的附件或投递回执为准，不提前声称对方已经收到语音。"
    ),
}
