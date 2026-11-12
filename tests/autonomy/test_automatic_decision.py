"""统一决策控制持续任务和学习，空闲轮询不请求付费模型。"""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.autonomy.test_independent import local_body

from agent_bot.autonomy.contracts import EpisodeCreate, Step, TaskCreate
from agent_bot.autonomy.service import AutonomyService


def decision(answer=False):
    """动作逐项可被拒绝，配置显式启用以覆盖生产分支。"""
    return SimpleNamespace(config=SimpleNamespace(chat_auto_decision_enabled=True),
                           allows=AsyncMock(return_value=answer))


async def test_idle_profile_never_requests_decision_model(store, memories):
    """空闲、无候选和无成熟反馈时持续轮询没有模型费用。"""
    profile = await store.create_profile(local_body(paused=False, allowed_actions=()))
    gate = decision()
    service = AutonomyService(store, memories, automatic_decision=gate)
    for _ in range(3):
        assert not await service.run_once(profile['id'])
    gate.allows.assert_not_awaited()


@pytest.mark.parametrize('action', ['draft', 'reflect'])
async def test_denial_cancels_step_without_generating(store, memories, action):
    """任务和自我反思均不得在拒绝后调用生成模型或进入重试。"""
    profile = await store.create_profile(local_body(paused=False, allowed_actions=(action,),
        model='model:1', input_cost_per_million=1, output_cost_per_million=1, daily_cost_limit=1))
    task = await store.create_task(profile['id'], TaskCreate(request_id='denied', goal='测试目标',
                                                            steps=(Step(action=action),)))
    gate, ai = decision(), SimpleNamespace(complete=AsyncMock())
    service = AutonomyService(store, memories, ai, automatic_decision=gate)
    assert await service.run_once(profile['id'])
    assert not await service.run_once(profile['id'])
    saved = next(item for item in await store.tasks(profile['id']) if item['id'] == task['id'])
    assert saved['status'] == 'cancelled'
    assert saved['error_code'] == 'AUTO_DECISION_DENIED'
    ai.complete.assert_not_awaited()
    assert gate.allows.await_args_list[0].args[0] == (
        'self_reflection' if action == 'reflect' else 'execute_task')


async def test_discovery_denial_is_not_reasked_for_same_event(store, memories, clock):
    """拒绝只消费候选标记，保留原事件并且下轮不会重复创建或计费。"""
    profile = await store.create_profile(local_body(paused=False, allowed_actions=('plan',),
                                                   discover_tasks=True))
    await store.ingest(profile['id'], EpisodeCreate(event_id='one', text='请帮我整理资料',
        task_requested=True, occurred_at=clock[0]))
    gate = decision()
    service = AutonomyService(store, memories, automatic_decision=gate)
    assert not await service.run_once(profile['id'])
    clock[0] += timedelta(seconds=61)
    assert not await service.run_once(profile['id'])
    assert not await store.tasks(profile['id'])
    assert (await store.episodes(profile['id']))[0]['text'] == '请帮我整理资料'
    gate.allows.assert_awaited_once()


async def test_reflection_cannot_learn_or_create_intent_after_denial(store, memories):
    """生成模型自带经验也必须丢弃，创建后续任务需另外经过统一判断。"""
    profile = await store.create_profile(local_body(paused=False, allowed_actions=('reflect',),
        model='model:1', input_cost_per_million=1, output_cost_per_million=1, daily_cost_limit=1,
        experience_learning=True, self_intent_discovery=True))
    await store.create_task(profile['id'], TaskCreate(request_id='reflect', goal='复盘',
                                                      steps=(Step(action='reflect'),)))
    gate = decision()

    async def allow(action, **kwargs):
        """允许反思，拒绝学习与创建新任务。"""
        return action == 'self_reflection'

    gate.allows.side_effect = allow
    ai = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content=json.dumps({
        'reflection': '观察完成', 'decision': 'create_task', 'intent': '生成更多事项',
        'wake_after_seconds': 3600,
        'experience': {'source_task_id': 'missing', 'applicability': '示例',
            'method': ['做法'], 'caution': '待验证', 'evidence_excerpt': '证据'},
    }))))
    service = AutonomyService(store, memories, ai, automatic_decision=gate)
    assert await service.run_once(profile['id'])
    tasks = await store.tasks(profile['id'])
    assert len(tasks) == 1 and tasks[0]['status'] == 'succeeded'
    assert tasks[0]['outputs'][0]['experience'] is None
    assert tasks[0]['outputs'][0]['decision'] == 'create_task'
    assert tasks[0]['reflection_result']['outcome'] == 'decision_denied'
    assert tasks[0]['reflection_result']['task_id'] is None
    assert not await store.experiences(profile['id'])
    assert [call.args[0] for call in gate.allows.await_args_list] == [
        'self_reflection', 'learn_experience', 'discover_task']


async def test_same_denied_evolution_evidence_is_not_reasked(store, memories):
    """足够的真实反馈才触发判断，拒绝保留证据但不改变习惯或重复计费。"""
    profile = await store.create_profile(local_body(paused=False, allowed_actions=()))
    for index in range(3):
        await store.send_message(profile['id'], f'feedback-{index}', '请简洁一点')
    gate = decision()
    service = AutonomyService(store, memories, automatic_decision=gate)
    evolution, state, _ = await service.research_evolution(profile['id'], auto_advance=True)
    assert state['traits']['verbosity'] == 0
    await service.research_evolution(profile['id'], auto_advance=True)
    gate.allows.assert_awaited_once()
    assert (await evolution.preview(state['id']))['evidence_ids']
