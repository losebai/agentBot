"""验证代别人创建提醒时目标与所有权分离，解析失败不入库，周期保留目标。"""

import json
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from tests.jobs.test_store import scope
from tests.jobs.test_tools import call, context, request, snapshot

from agent_bot.agent.contracts import ExecutionAuthority
from agent_bot.ai.errors import AiError
from agent_bot.jobs.store import JobStore
from agent_bot.jobs.tools import JobTools
from agent_bot.models import ChatContext


def bind(store, tool_context):
    """使用真实工具及固定 QQ 授权，群成员列表由测试显式提供。"""
    return JobTools(store).bind(snapshot(), request(), tool_context, ExecutionAuthority(
        entry='qq', allowed_tools=('job',),
    ))


@pytest.mark.parametrize('target', ['阿君', '10004'])
async def test_other_member_target_survives_restart_and_recurring_acknowledgement(
    job_store, job_clock, job_database, target,
):
    """提醒对象经当前群验证后固定保存，重启及续排不改成创建者。"""
    provider = AsyncMock(return_value=[{'user_id': 10004, 'nickname': '阿君'}])
    tool_context = context(group_member_provider=provider)
    session = bind(job_store, tool_context)
    result = await session.call(call({
        'action': 'create', 'prompt': '提醒阿君回家吃饭', 'delaySeconds': 1,
        'repeatIntervalSeconds': 60, 'mentionTarget': target,
    }))
    first = json.loads(result.content)['jobs'][0]
    assert first['senderId'] == '10002' and first['mentionTargetId'] == '10004'
    assert tool_context.reply_collector.reply is None
    provider.assert_awaited_once()
    with pytest.raises(AiError, match='JOB_NOT_FOUND'):
        await job_store.cancel(scope(sender_id='10004'), first['id'])

    restored = JobStore(job_store.params, connect=job_database.connect, clock=lambda: job_clock[0])
    job_clock[0] += timedelta(seconds=1)
    running = await restored.claim_due()
    assert running.mention_target_id == '10004'
    await restored.finish(running.id, lease_token=running.lease_token, result='回家吃饭啦')
    assert (await restored.pending_results('10001'))[0].mention_target_id == '10004'
    await restored.acknowledge('10001', running.id)
    child = next(row for row in await restored.list_owned(scope()) if row.status == 'PENDING')
    assert child.id != running.id and child.mention_target_id == '10004'
    assert child.sender_id == '10002'


@pytest.mark.parametrize('target,members,code', [
    (None, [], 'JOB_MENTION_TARGET_REQUIRED'),
    ('不存在', [{'user_id': 10004, 'nickname': '阿君'}], 'JOB_MENTION_NOT_FOUND'),
    ('10005', [{'user_id': 10004, 'nickname': '阿君'}], 'JOB_MENTION_NOT_FOUND'),
    ('阿君', [{'user_id': 10004, 'nickname': '阿君'},
            {'user_id': 10005, 'nickname': '阿君'}], 'JOB_MENTION_AMBIGUOUS'),
    ('10001', [{'user_id': 10001}], 'JOB_MENTION_INVALID'),
])
async def test_missing_or_unverified_target_cannot_create_a_group_job(
    job_store, target, members, code,
):
    """姓名缺失、重名、非本群成员及机器人自身均不能降级为 @ 创建者。"""
    session = bind(job_store, context(group_members=members))
    result = await session.call(call({
        'action': 'create', 'prompt': '稍后转告阿君', 'delaySeconds': 1,
        'mentionTarget': target,
    }))
    assert result.is_error and json.loads(result.content)['code'] == code
    assert await job_store.list_owned(scope()) == ()


@pytest.mark.parametrize('target,expected', [('self', '10002'), ('none', None)])
async def test_self_and_unmentioned_group_jobs_have_explicit_delivery(job_store, target, expected):
    """无需查成员即可明确提醒自己或不 @，两者不会因公开结果默认值混淆。"""
    provider = AsyncMock()
    session = bind(job_store, context(group_member_provider=provider))
    result = await session.call(call({
        'action': 'create', 'prompt': '稍后提醒', 'delaySeconds': 1, 'mentionTarget': target,
    }))
    created = json.loads(result.content)['jobs'][0]
    assert created['mentionTargetId'] == expected
    assert (await job_store.get(scope(), created['id'])).mention_target_id == expected
    provider.assert_not_awaited()


@pytest.mark.parametrize('target,allowed', [(None, True), ('self', True), ('10004', False)])
async def test_private_job_cannot_redirect_its_recipient(job_store, target, allowed):
    """私聊始终向原发起人投递，不允许用群提醒参数选择其他收件人。"""
    session = bind(job_store, context(chat_context=ChatContext(
        botId='10001', senderId='10002', scene='private',
    )))
    result = await session.call(call({
        'action': 'create', 'prompt': '稍后提醒', 'delaySeconds': 1, 'mentionTarget': target,
    }))
    assert result.is_error is not allowed
    if allowed:
        assert json.loads(result.content)['jobs'][0]['mentionTargetId'] is None
    else:
        assert json.loads(result.content)['code'] == 'JOB_MENTION_PRIVATE_FORBIDDEN'
