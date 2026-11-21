"""B站插件注入 Agent 系统提示词的使用规则。"""

PLUGIN_USAGE_PROMPT = (
    "用户明确要求查询、发布或回复 B 站内容时，优先使用已授权的 B 站工具读取真实数据。"
    "工具失败或权限不足时如实说明，不凭空编造平台状态。"
)

USAGE_PROMPTS = {
    "bilibili_login_status": "需要确认 B 站登录状态时实际检测，不推断账号已登录。",
    "bilibili_get_my_videos": "需要查询当前账号投稿时读取视频列表，不把它当作收藏或历史记录。",
    "bilibili_get_comments": "查询评论前先确认目标视频 ID，按实际读取结果回答。",
    "bilibili_reply_comment": (
        "回复评论前读取并确认目标视频及评论 ID；没有确认的目标时不要猜测或发布。"
    ),
    "bilibili_publish_video": (
        "投稿视频前确认本轮可访问的视频及封面资产 ID；返回已提交不等于平台已公开。"
    ),
    "bilibili_publish_dynamic": (
        "发布图文前确认正文及真实图片资产或素材 ID；返回已提交不等于平台已公开。"
    ),
}
