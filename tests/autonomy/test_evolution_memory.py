"""演进研究使用真实偏好记忆，遗忘、冲突、来源隔离与重复研究保持可验证。"""

from dataclasses import replace

import pytest

from agent_bot.agent.errors import AgentError
from agent_bot.autonomy.contracts import (
    EpisodeCreate,
    Identity,
    LocalOwner,
    Policy,
    ProfileCreate,
    ProfileUpdate,
)
from agent_bot.autonomy.service import AutonomyService, memory_identity
from agent_bot.memory.contracts import MemoryUpdate
from agent_bot.services.tagged_memory import MemoryArguments


def local_body():
    """创建不依赖平台的测试主体。"""
    return ProfileCreate(owner=LocalOwner(agent_key='local', participant_id='human',
                                         session_id='local'), identity=Identity(name='助手'))


async def test_research_uses_own_preference_and_rechecks_forgetting(store, memories):
    """无需固定反馈句或跨日等待；预览后遗忘会使旧研究失效。"""
    profile = await store.create_profile(local_body())
    identity = replace(memory_identity(profile['owner']), source_text='我喜欢简洁的回答',
                       source_event_id='preference-one', source_time=store.clock())
    result = memories.execute(identity, MemoryArguments(
        action='save', scope='user', key='style', content='用户偏好简洁的回答',
        tags=('表达',), kind='preference', source_excerpt='我喜欢简洁的回答',
        retention_reason='stable_preference'))
    service = AutonomyService(store, memories)
    evolution, state, preferences = await service.research_evolution(profile['id'])
    research = await evolution.preview(state['id'], memories=preferences)
    assert research['after']['verbosity'] == -1
    assert research['memory_evidence'][0]['memory_id'] == result.records[0].id
    assert state['traits']['verbosity'] == 0
    memories.execute(identity, MemoryArguments(action='forget', scope='user', key='style'))
    _evolution, _state, current = await service.research_evolution(profile['id'])
    with pytest.raises(AgentError, match='AGENT_CONFIG_CONFLICT'):
        await evolution.advance_profile(state['id'], memories=current,
            expected_revision=research['revision'], preview_key=research['preview_key'])
    assert (await evolution.preview(state['id']))['after']['verbosity'] == 0


async def test_memory_application_deduplicates_research_and_updated_tags(store, memories):
    """同条记忆重复研究或仅编辑标签不能再升档，其他身份没有这份偏好。"""
    profile = await store.create_profile(local_body())
    identity = replace(memory_identity(profile['owner']), source_text='我喜欢温柔的语气',
                       source_event_id='preference-two', source_time=store.clock())
    saved = memories.execute(identity, MemoryArguments(
        action='save', scope='user', key='tone', content='用户喜欢温柔的语气',
        tags=('表达',), kind='preference', source_excerpt='我喜欢温柔的语气',
        retention_reason='stable_preference'))
    service = AutonomyService(store, memories)
    evolution, state, preferences = await service.research_evolution(profile['id'])
    research = await evolution.preview(state['id'], memories=preferences)
    changed = await evolution.advance_profile(state['id'], memories=preferences,
        expected_revision=research['revision'], preview_key=research['preview_key'])
    assert changed['traits']['warmth'] == 1
    memories.admin_update(saved.records[0].id, MemoryUpdate(
        expected_revision=saved.records[0].revision, tags=('新标签',), reason='整理标签'))
    _, again, preferences = await service.research_evolution(profile['id'])
    research = await evolution.preview(again['id'], memories=preferences)
    assert research['after']['warmth'] == 1
    foreign = replace(identity, user_id='someone-else')
    assert memories.evolution_preferences(foreign) == ()


async def test_manual_research_reads_saved_conversation_without_worker(store, memories):
    """暂停中的对话也可研究，不必等待付费模型先执行消息。"""
    profile = await store.create_profile(local_body())
    await store.send_message(profile['id'], 'feedback', '请简洁一点')
    evolution, state, preferences = await AutonomyService(store, memories).research_evolution(
        profile['id'])
    research = await evolution.preview(state['id'], memories=preferences)
    assert research['after']['verbosity'] == -1
    assert state['traits']['verbosity'] == 0


async def test_opposing_memory_cancels_support_and_disputed_memory_is_excluded(store, memories):
    """研究同时考虑反向偏好，冲突记忆不能当作确认偏好继续推动。"""
    profile = await store.create_profile(local_body())
    identity = memory_identity(profile['owner'])
    ids = []
    for index, text in enumerate(('我喜欢简洁的回答', '我喜欢详细的回答')):
        saved = memories.execute(replace(identity, source_text=text,
            source_event_id=f'preference-{index}', source_time=store.clock()), MemoryArguments(
            action='save', scope='user', key=f'style-{index}', content=text,
            tags=('表达',), kind='preference', source_excerpt=text,
            retention_reason='stable_preference'))
        ids.append(saved.records[0].id)
    service = AutonomyService(store, memories)
    evolution, state, preferences = await service.research_evolution(profile['id'])
    research = await evolution.preview(state['id'], memories=preferences)
    assert research['after']['verbosity'] == 0
    import sqlite3

    with sqlite3.connect(store.params.sqlite_path) as db:
        db.execute("UPDATE chat_tagged_memory SET status='disputed' WHERE id=?", (ids[1],))
    evolution, state, preferences = await service.research_evolution(profile['id'])
    assert len(preferences) == 1
    assert (await evolution.preview(state['id'], memories=preferences))['after']['verbosity'] == -1


async def test_ordinary_chat_evolution_collects_long_term_preference(store, memories):
    """普通真实对话也读取本人偏好记忆，手动预览能显示真实来源。"""
    from datetime import datetime, timezone

    from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
    from agent_bot.evolution.service import EvolutionService
    from agent_bot.evolution.store import EvolutionStore
    from agent_bot.services.tagged_memory import MemoryIdentity
    from agent_bot.state import ConversationSourceBinding, current_conversation_source

    identity = MemoryIdentity(bot_id='10001', user_id='10002', session_id='chat',
        source_text='我喜欢简洁的回答', source_event_id='source-one',
        source_time=datetime.now(timezone.utc))
    memories.execute(identity, MemoryArguments(action='save', scope='user', key='style',
        content='用户喜欢简洁的回答', kind='preference', tags=('表达',),
        source_excerpt=identity.source_text, retention_reason='stable_preference'))
    evolution = EvolutionStore(store.params, connect=store.connect)
    learner = EvolutionService(evolution, secret='offline', memories=memories)
    token = current_conversation_source.set(ConversationSourceBinding('chat', {
        'source_kind': 'user', 'platform': 'qq', 'bot_id': '10001', 'speaker_id': '10002',
        'source_event_id': 'current', 'source_text': '今天好',
    }, datetime.now(timezone.utc)))
    try:
        await learner.suggestions(None, AgentRequest(prompt='今天好', session_id='chat',
            request_id='one'), ExecutionAuthority(entry='qq'))
    finally:
        current_conversation_source.reset(token)
    profile = (await evolution.profiles(None))['items'][0]
    preview = await evolution.preview(profile['id'])
    assert preview['after']['verbosity'] == -1
    assert preview['memory_evidence'][0]['excerpt'] == '我喜欢简洁的回答'


async def test_idle_worker_evolves_saved_memories_without_tasks_or_model(store, memories):
    """无任务、无模型和零预算时，worker 仍自动研究偏好；重启不重复应用。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    profile = await store.create_profile(ProfileCreate(
        owner=LocalOwner(agent_key='idle', participant_id='human', session_id='idle'),
        identity=Identity(name='助手'), policy=Policy(paused=False, allowed_actions=())))
    identity = memory_identity(profile['owner'])
    for index, text in enumerate(('我喜欢简洁的回答', '用户偏好简洁的回答', '请简洁一点')):
        memories.execute(replace(identity, source_text=text,
            source_event_id=f'preference-{index}', source_time=store.clock()), MemoryArguments(
            action='save', scope='user', key=f'style-{index}', content=text,
            tags=('表达',), kind='preference', source_excerpt=text,
            retention_reason='stable_preference'))
    ai = SimpleNamespace(complete=AsyncMock())
    assert not await AutonomyService(store, memories, ai).run_once(profile['id'])
    profile_id = await store.evolution_profile(profile['id'])
    from agent_bot.evolution.store import EvolutionStore

    evolution = EvolutionStore(store.params, connect=store.connect, clock=store.clock)
    history = await evolution.record_history(profile_id)
    assert history['profile']['traits']['verbosity'] == -1
    assert sum(row['kind'] == 'change' for row in history['items']) == 1
    assert await store.tasks(profile['id']) == []
    assert (await store.get_profile(profile['id']))['usage'].get('model_calls', 0) == 0
    assert not await AutonomyService(store, memories, ai).run_once(profile['id'])
    assert (await evolution.record_history(profile_id))['profile']['traits']['verbosity'] == -1
    ai.complete.assert_not_awaited()


async def test_background_evolution_honors_pause_and_batches_opposing_episodes(store, memories):
    """暂停不学习；恢复后完整批次先抵消反向证据，不受遍历次序影响。"""
    profile = await store.create_profile(local_body())
    # 存情节不创建任务，证明演进不再依赖模型步骤才能触发。
    for index, text in enumerate(['请简洁一点'] * 3 + ['请详细一点'] * 3):
        await store.ingest(profile['id'], EpisodeCreate(event_id=str(index), text=text,
                                                       occurred_at=store.clock()))
    service = AutonomyService(store, memories)
    assert not await service.run_once(profile['id'])
    assert await store.evolution_profile(profile['id']) is None
    await store.update_profile(profile['id'], ProfileUpdate(expected_revision=profile['revision'],
        policy=Policy(paused=False, allowed_actions=())))
    assert not await service.run_once(profile['id'])
    from agent_bot.evolution.store import EvolutionStore

    evolution = EvolutionStore(store.params, connect=store.connect, clock=store.clock)
    profile_id = await store.evolution_profile(profile['id'])
    history = await evolution.record_history(profile_id)
    assert history['profile']['traits']['verbosity'] == 0
    assert not any(row['kind'] == 'change' for row in history['items'])
    await evolution.configure(None, expected_revision=0, enabled=False)
    for index in range(3):
        await store.ingest(profile['id'], EpisodeCreate(event_id=f'extra-{index}',
            text='请简洁一点', occurred_at=store.clock()))
    assert not await service.run_once(profile['id'])
    assert (await evolution.record_history(profile_id))['profile']['traits']['verbosity'] == 0
    await evolution.configure(None, expected_revision=1, enabled=True)
    assert not await service.run_once(profile['id'])
    assert (await evolution.record_history(profile_id))['profile']['traits']['verbosity'] == -1
