"""用隔离数据库和阻塞模型替身验证学习与回复、来源上下文及资源寿命分离。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.ai.errors import AiError
from agent_bot.evolution.service import EvolutionService
from agent_bot.services.request_deadline import remaining_timeout, request_deadline
from agent_bot.state import ConversationSourceBinding, current_conversation_source

from .test_evolution import START, evolution  # noqa: F401
from .test_service import service_for


def bound_source(text='以后请简洁一点', *, user='human', event='event'):
    """只构造当前真人原话，避免把模型提示或其他会话当作学习证据。"""
    return ConversationSourceBinding('s', {
        'source_kind': 'user', 'platform': 'qq', 'bot_id': 'bot',
        'speaker_id': user, 'source_event_id': event, 'source_text': text,
    }, START)


@pytest.mark.parametrize('failure', [False, True])
async def test_reply_finishes_while_personality_decision_is_blocked(
    evolution, agent_database, agent_params, failure,  # noqa: F811
):
    """学习模型未返回或随后超时，当前回复均正常完成且只使用旧习惯。"""
    store, agent_id = evolution
    entered, release = asyncio.Event(), asyncio.Event()

    async def decide(*args, **kwargs):
        """模型结果由测试控制，不允许网络调用或真实延时决定测试结果。"""
        entered.set()
        await release.wait()
        if failure:
            raise AiError('AI_TIMEOUT', status_code=504)
        return True

    gate = SimpleNamespace(allows=AsyncMock(side_effect=decide),
                           service=SimpleNamespace(aclose=AsyncMock()))
    learner = EvolutionService(store, secret='offline', automatic_decision=gate)
    subject = learner._key('qq', 'bot', 'human')
    for index in range(3):
        await store.observe(None, subject_key=subject, source_key=f'old-{index}',
                            text='以后请简洁一点', observed_at=START)
    service = service_for(agent_database, agent_params)
    service.evolution = learner
    token = current_conversation_source.set(bound_source('以后请详细一点'))
    try:
        result = await asyncio.wait_for(service.complete(AgentRequest(
            agent_code='helper', prompt='当前问题', session_id='s', request_id='reply',
        ), ExecutionAuthority(entry='qq', allowed_tools=('lookup',))), 5)
        await asyncio.wait_for(entered.wait(), 5)
        assert result.content
        assert not release.is_set()
        system = '\n'.join(message.text for message in
                           service.providers['openai-chat'].calls[0].messages
                           if message.role == 'system')
        assert '优先简洁概括' in system
        assert (await store.profiles(agent_id))['items'] == []
        release.set()
        await asyncio.wait_for(learner.wait_until_idle(), 5)
        assert len((await store.profiles(agent_id))['items']) == int(not failure)
        assert service.active == 0
        run = (await service.records.list_runs()).items[0]
        assert run.status == 'completed'
    finally:
        current_conversation_source.reset(token)
        await service.aclose()


async def test_learning_captures_source_and_has_its_own_deadline(evolution, monkeypatch):  # noqa: F811
    """回复期限过后仍可后台学习，排队的不同真人不会串用最后一次请求的来源。"""
    store, _ = evolution
    entered, release = asyncio.Event(), asyncio.Event()
    now = [0.0]
    monkeypatch.setattr('agent_bot.services.request_deadline.monotonic', lambda: now[0])

    async def decide(*args, **kwargs):
        """释放时原回复已经过期，后台必须具有独立期限。"""
        entered.set()
        await release.wait()
        assert remaining_timeout(30) == 30
        return True

    gate = SimpleNamespace(allows=AsyncMock(side_effect=decide),
                           service=SimpleNamespace(aclose=AsyncMock()))
    learner = EvolutionService(store, secret='offline', automatic_decision=gate)
    try:
        for index, user in enumerate(('one', 'two')):
            token = current_conversation_source.set(bound_source(user=user, event=f'e-{index}'))
            try:
                with request_deadline(1):
                    await learner.suggestions(None, AgentRequest(
                        prompt='不可信模型提示', session_id='s', request_id=f'r-{index}',
                    ), ExecutionAuthority(entry='qq'))
            finally:
                current_conversation_source.reset(token)
        await asyncio.wait_for(entered.wait(), 5)
        assert gate.allows.await_count == 1
        assert (await store.profiles(None))['items'] == []
        now[0] = 2.0
        release.set()
        await asyncio.wait_for(learner.wait_until_idle(), 5)
        profiles = (await store.profiles(None))['items']
        assert len(profiles) == 2
        assert gate.allows.await_count == 2
        for profile in profiles:
            events = (await store.history(None, profile['id']))['items']
            assert [event['excerpt'] for event in events] == ['以后请简洁一点']
        assert {profile['subject_key'] for profile in profiles} == {
            learner._key('qq', 'bot', user) for user in ('one', 'two')}
    finally:
        await learner.aclose()


async def test_closing_agent_cancels_learning_before_releasing_clients(
    evolution, agent_database, agent_params,  # noqa: F811
):
    """热刷新或退出取消当前判断和排队项，等待结束后才关闭独立模型客户端。"""
    store, _ = evolution
    entered = asyncio.Event()
    events = []

    async def decide(*args, **kwargs):
        """取消清理有一个调度点，防止先关客户端再结束后台请求。"""
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            events.append('cancelled')

    client = SimpleNamespace(aclose=AsyncMock(side_effect=lambda: events.append('closed')))
    gate = SimpleNamespace(allows=AsyncMock(side_effect=decide), service=client)
    learner = EvolutionService(store, secret='offline', automatic_decision=gate)
    service = service_for(agent_database, agent_params)
    service.evolution = learner
    try:
        for index in range(2):
            await learner.suggestions(None, AgentRequest(
                prompt='以后请简洁一点', session_id='admin', request_id=f'r-{index}',
            ), ExecutionAuthority(entry='admin'))
        await asyncio.wait_for(entered.wait(), 5)
    finally:
        await service.aclose()
    await asyncio.wait_for(learner.wait_until_idle(), 5)
    await learner.aclose()
    assert events == ['cancelled', 'closed']
    assert gate.allows.await_count == 1
    assert (await store.profiles(None))['items'] == []


@pytest.mark.parametrize(
    'global_enabled, agent_enabled', [(False, False), (True, False), (False, True)],
)
async def test_learning_only_requests_decision_for_enabled_scopes(
    evolution, global_enabled, agent_enabled,  # noqa: F811
):
    """所有范围暂停时不发起模型调用，打开任一范围只学习该范围。"""
    store, agent_id = evolution
    await store.configure(None, expected_revision=0, enabled=global_enabled)
    await store.configure(agent_id, expected_revision=0, enabled=agent_enabled)
    gate = SimpleNamespace(allows=AsyncMock(return_value=True),
                           service=SimpleNamespace(aclose=AsyncMock()))
    learner = EvolutionService(store, secret='offline', automatic_decision=gate)
    try:
        await learner.suggestions(agent_id, AgentRequest(
            prompt='以后请简洁一点', session_id='admin', request_id='feedback',
        ), ExecutionAuthority(entry='admin'))
        await asyncio.wait_for(learner.wait_until_idle(), 5)
        if global_enabled or agent_enabled:
            gate.allows.assert_awaited_once_with(
                'evolve_personality', context='以后请简洁一点', session_id='admin',
            )
        else:
            gate.allows.assert_not_awaited()
        assert bool((await store.profiles(None))['items']) is global_enabled
        assert bool((await store.profiles(agent_id))['items']) is agent_enabled
    finally:
        await learner.aclose()


async def test_failed_learning_does_not_discard_the_next_source(evolution):  # noqa: F811
    """单条判断失败不重试，后续来源继续独立学习。"""
    store, _ = evolution
    gate = SimpleNamespace(allows=AsyncMock(side_effect=[AiError('AI_TIMEOUT'), True]),
                           service=SimpleNamespace(aclose=AsyncMock()))
    learner = EvolutionService(store, secret='offline', automatic_decision=gate)
    try:
        for index in range(2):
            await learner.suggestions(None, AgentRequest(
                prompt='以后请简洁一点', session_id='admin', request_id=f'r-{index}',
            ), ExecutionAuthority(entry='admin'))
        await asyncio.wait_for(learner.wait_until_idle(), 5)
        profiles = (await store.profiles(None))['items']
        assert len(profiles) == 1
        events = (await store.history(None, profiles[0]['id']))['items']
        assert len(events) == 1
        assert gate.allows.await_count == 2
    finally:
        await learner.aclose()
