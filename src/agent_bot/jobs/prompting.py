"""向任务正文生成器提供真实投递计划，不把计划描述成已经发送成功。"""

from agent_bot.jobs.contracts import JobView
from agent_bot.models import ChatMessage


def delivery_context(job: JobView) -> ChatMessage:
    """仅从宿主已绑定字段构造投递说明，避免模型因缺少发送工具误报权限不足。"""
    if job.scene == 'group' and job.mention_target_id is not None:
        target = (
            f'本任务已绑定群 {job.group_id} 的原生 @ 目标 QQ {job.mention_target_id}。'
            '宿主会在发送第一段正文时自动附加该目标的原生 @；'
            '本轮无需再次调用 mention_member，也无需自行查找或选择提醒对象。'
            'mention_member 未出现在本轮工具列表，不代表这次已绑定的 @ 没有权限。'
            '不要声称没有 @ 权限、没圈上目标或只能口头喊人，也不要在正文模拟 @ 标记。'
            '不要另行通知任务创建人，正文只面向已绑定的提醒目标。'
        )
    elif job.scene == 'group':
        target = (
            '本任务明确只发送群正文，不附加原生 @；不需要为此解释权限或道歉。'
            '直接生成群正文，不另行通知任务创建人。'
        )
    else:
        target = (
            '本任务向原发起人的私聊会话投递，群聊 @ 不适用，不需要解释 @ 权限。'
            '直接生成任务正文，不附加创建成功或执行状态通知。'
        )
    return ChatMessage(role='system', content=(
        '[定时任务投递说明]\n'
        '当前任务已经到期，请直接生成这次要发送的正文，不再回复已安排或稍后执行。'
        + target
        + '正文保持用户要求的语气和长度，不向收件人叙述工具权限、投递机制或内部状态。'
        '这是待执行的投递计划，尚未实际发送；不要提前声称已发送、已 @ 或已送达。'
        '其他工具确实失败时仍须根据真实回执说明，不能把投递计划当作工具成功回执。'
        '\n[/定时任务投递说明]'
    ))
