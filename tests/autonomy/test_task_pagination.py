"""任务页码在数据库端切片并核对身份，总数包含终态且排序稳定。"""

from datetime import timedelta

import pytest

from agent_bot.ai.errors import AiError
from agent_bot.autonomy.contracts import (
    Identity,
    LocalOwner,
    Policy,
    ProfileCreate,
    Step,
    TaskCreate,
)
from agent_bot.autonomy.store import AutonomyStore


async def test_task_page_orders_counts_and_isolates_profiles(store, clock):
    """相同时间按主键排序，跨页不重叠；空页与另一身份不会混入当前计数。"""
    profile = await store.create_profile(ProfileCreate(
        owner=LocalOwner(agent_key='test', participant_id='one', session_id='one'),
        identity=Identity(name='分页测试'),
    ))
    id = profile['id']
    created = []
    for index in range(5):
        if index == 3:
            clock[0] += timedelta(seconds=1)
        created.append(await store.create_task(id, TaskCreate(
            request_id=str(index), goal=str(index), steps=(Step(action='recall'),),
        )))
    await store.decide_task(id, created[0]['id'], created[0]['revision'], False)
    other = await store.create_profile(ProfileCreate(
        owner=LocalOwner(agent_key='test', participant_id='two', session_id='two'),
        identity=Identity(name='其他身份'),
    ))
    await store.create_task(other['id'], TaskCreate(request_id='other', goal='不能混入'))
    pages = [await store.task_page(id, page=page, limit=2) for page in range(1, 5)]
    expected = sorted([row['id'] for row in created[3:]], reverse=True)
    expected += sorted([row['id'] for row in created[:3]], reverse=True)
    assert [row['id'] for page in pages for row in page['items']] == expected
    assert [len(page['items']) for page in pages] == [2, 2, 1, 0]
    assert all(page['total'] == 5 for page in pages)
    assert (await store.task_page(other['id']))['total'] == 1
    stranger = AutonomyStore(store.params, connect=store.connect, secret='other-secret')
    with pytest.raises(AiError, match='AUTONOMY_NOT_FOUND'):
        await stranger.task_page(id)


@pytest.mark.parametrize('options', [{'page': 0}, {'page': True}, {'limit': 0}, {'limit': 101}])
async def test_task_page_rejects_invalid_bounds(store, options):
    """非法页码和条数不能进入SQL偏移计算。"""
    with pytest.raises(AiError, match='AI_INVALID_PAGE'):
        await store.task_page('unused', **options)


@pytest.mark.parametrize('outcome', ['succeeded', 'failed', 'cancelled'])
async def test_task_times_preserve_terminal_event_and_recover_old_audit(store, clock, outcome):
    """完成时间取终态事件，后续经验写入不改变它；旧任务可由审计恢复准确时间。"""
    profile = await store.create_profile(ProfileCreate(
        owner=LocalOwner(agent_key='times', participant_id='one', session_id='one'),
        identity=Identity(name='时间测试'),
        policy=Policy(paused=False, allowed_actions=('recall',), max_attempts=1),
    ))
    id = profile['id']
    created_at = clock[0].isoformat()
    task = await store.create_task(id, TaskCreate(
        request_id='times', goal='记录时间', steps=(Step(action='recall'),),
    ))
    assert task['created_at'] == created_at and task['completed_at'] is None
    clock[0] += timedelta(seconds=10)
    if outcome == 'cancelled':
        await store.decide_task(id, task['id'], task['revision'], False)
    else:
        claim = await store.claim(id)
        assert (await store.task_page(id))['items'][0]['completed_at'] is None
        await store.finish(id, task['id'], claim['lease_token'], output='完成',
                           error='TEST_FAILURE' if outcome == 'failed' else None)
    completed_at = clock[0].isoformat()
    result = (await store.task_page(id))['items'][0]
    assert result['created_at'] == created_at and result['completed_at'] == completed_at
    assert result['status'] == outcome
    clock[0] += timedelta(hours=1)

    def update_checkpoint(connection):
        """复现经验整理修改任务文档，不能用updated_at充当完成时间。"""
        row = store._task(connection, id, task['id'])
        row['document']['experience_reviewed'] = True
        store._save_task(connection, row)

    await store.run(update_checkpoint, write=True)
    assert (await store.task_page(id))['items'][0]['completed_at'] == completed_at

    def legacy_checkpoint(connection):
        """模拟没有新完成字段的历史任务，保留真实终态审计。"""
        row = store._task(connection, id, task['id'])
        row['document'].pop('completed_at')
        store._save_task(connection, row)

    await store.run(legacy_checkpoint, write=True)
    assert (await store.task_page(id))['items'][0]['completed_at'] == completed_at
