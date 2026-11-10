"""独立Agent的本地身份、持久对话和研究不依赖QQ账户或真实模型。"""

import json
from dataclasses import replace
from datetime import timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.ai.call_origin import autonomy_call
from agent_bot.ai.errors import AiError
from agent_bot.autonomy.contracts import (
    Identity,
    LocalOwner,
    Policy,
    ProfileCreate,
    ProfileUpdate,
    Step,
    TaskCreate,
)
from agent_bot.autonomy.service import AutonomyService, memory_identity
from agent_bot.autonomy.store import AutonomyStore
from agent_bot.memory.policy import utc_now
from agent_bot.services.tagged_memory import MemoryArguments


def local_body(**policy):
    """本地参与者完全使用非平台标识，预算由测试显式允许。"""
    return ProfileCreate(owner=LocalOwner(agent_key='agent-alice', participant_id='human',
                                         session_id='local-session'),
                         identity=Identity(name='Alice'), policy=Policy(**policy))


async def test_local_messages_resume_in_order_and_keep_context_without_qq(store, memories):
    """本地消息与任务原子幂等，重启保留前文并把结果保存在独立对话中。"""
    profile = await store.create_profile(local_body(
        paused=False, allowed_actions=('draft',), model='model:1',
        input_cost_per_million=1, output_cost_per_million=1, daily_cost_limit=1))
    id = profile['id']
    first = await store.send_message(id, 'message-1', '我叫小白')
    assert (await store.send_message(id, 'message-1', '我叫小白'))['id'] == first['id']
    with pytest.raises(AiError, match='AUTONOMY_CONFLICT'):
        await store.send_message(id, 'message-1', '覆盖原文')
    second = await store.send_message(id, 'message-2', '我叫什么？')
    replies = iter(['你好，小白。', '你叫小白。'])

    async def complete(request):
        """用户直接对话保持普通来源，不继承后台循环标记。"""
        assert not autonomy_call.get()
        return SimpleNamespace(content=next(replies))

    ai = SimpleNamespace(complete=AsyncMock(side_effect=complete))
    restored = AutonomyStore(store.params, connect=store.connect, clock=store.clock,
                             secret='offline-autonomy-secret')
    service = AutonomyService(restored, memories, ai)
    assert await service.run_once(id)
    assert await service.run_once(id)
    data = json.loads(ai.complete.await_args_list[1].args[0].prompt)
    assert data['conversation'] == [{'role': 'user', 'content': '我叫小白'},
                                    {'role': 'assistant', 'content': '你好，小白。'}]
    assert (await store.tasks(id))[0]['status'] == 'succeeded'
    assert any(row['task'] and row['task']['id'] == second['id']
               and row['task']['outputs'] == ['你叫小白。']
               for row in (await restored.conversations(id))['items'])
    def count(connection):
        """本地回复不得创建任何QQ出站任务。"""
        from agent_bot.ai.database import query
        return query(connection, 'SELECT COUNT(*) AS count FROM agent_bot_job', one=True)['count']
    assert await store.run(count) == 0
    identity = memory_identity(profile['owner'])
    assert identity.bot_id == 'local-agent:agent-alice' and identity.user_id == 'human'


async def test_local_pause_is_queue_boundary_and_qq_policy_is_rejected(store):
    """暂停可保存消息但不能领取；外部出站开关不能通过更新绕过本地边界。"""
    profile = await store.create_profile(local_body())
    id = profile['id']
    await store.send_message(id, 'paused', '暂停时收到的消息')
    assert await store.claim(id) is None
    with pytest.raises(AiError, match='AUTONOMY_LOCAL_CHANNEL_REQUIRED'):
        await store.update_profile(id, ProfileUpdate(expected_revision=1,
                                   policy=Policy(notify_qq=True)))
    assert (await store.get_profile(id))['policy']['notify_qq'] is False
    stranger = AutonomyStore(store.params, connect=store.connect, secret='other-secret')
    with pytest.raises(AiError, match='AUTONOMY_NOT_FOUND'):
        await stranger.send_message(id, 'bad', '不可读取别人的会话')


@pytest.mark.parametrize('action', ['draft', 'plan', 'reflect'])
@pytest.mark.parametrize('padding', ['', '资料' * 480])
async def test_model_steps_include_recent_authorized_memory_and_chat(
    store, memories, action, padding,
):
    """后台步骤读取创建任务之后的新对话，注入当前有效记忆且不串用其他身份。"""
    profile = await store.create_profile(local_body(
        model='model:1', input_cost_per_million=1, output_cost_per_million=1,
        daily_cost_limit=10,
    ))
    id = profile['id']
    task = await store.create_task(id, TaskCreate(
        request_id='background', goal='整理现状', steps=(Step(action=action),),
    ))
    chat = await store.send_message(id, 'later-chat', '我叫小白')
    # 用持久任务结果模拟此前已完成的对话，无需调用模型或平台。
    def complete_chat(connection):
        """同事务更新对话检查点，供后续后台任务读取。"""
        row = store._task(connection, id, chat['id'])
        row['document']['outputs'] = ['你好，小白。']
        row['status'] = 'succeeded'
        store._save_task(connection, row)
    await store.run(complete_chat, write=True)
    identity = memory_identity(profile['owner'])
    for number in range(10):
        text = f'第{number}条已确认资料{padding}'
        memories.execute(replace(identity, source_text=text), MemoryArguments(
            action='save', scope='user', key=f'资料{number}', content=text,
            tags=('资料',), source_excerpt=text[:100],
        ))
    foreign = replace(identity, user_id='other', source_text='他人的秘密')
    memories.execute(foreign, MemoryArguments(
        action='save', scope='user', key='秘密', content='他人的秘密',
        tags=('资料',), source_excerpt='他人的秘密',
    ))
    expired = replace(identity, source_text='过期约定')
    expired_at = (utc_now() - timedelta(days=1)).replace(tzinfo=timezone.utc)
    memories.execute(expired, MemoryArguments(
        action='save', scope='user', key='过期', content='过期约定',
        tags=('资料',), source_excerpt='过期约定', valid_until=expired_at,
    ))

    async def complete(request):
        """调用时验证来源上下文，退出后不得污染直接对话。"""
        assert autonomy_call.get()
        return SimpleNamespace(content='完成')

    ai = SimpleNamespace(complete=AsyncMock(side_effect=complete))
    claim = {**task, 'owner': profile['owner'], 'identity': profile['identity'],
             'policy': profile['policy'], 'step': {'action': action}}
    await AutonomyService(store, memories, ai)._model(claim, '处理目标', {'goal': task['goal']})
    request = ai.complete.await_args.args[0]
    data = json.loads(request.prompt)
    assert data['conversation'] == [
        {'role': 'user', 'content': '我叫小白'},
        {'role': 'assistant', 'content': '你好，小白。'},
    ]
    selected = data['recent_memory']
    assert 0 < len(selected) < 8 if padding else len(selected) == 8
    assert [row['content'] for row in selected] == [
        f'第{number}条已确认资料{padding}' for number in range(9, 9 - len(selected), -1)
    ]
    assert not autonomy_call.get()
    assert '他人的秘密' not in request.prompt and '过期约定' not in request.prompt
    assert len(request.messages[0].content) + len(request.prompt) <= 8000
