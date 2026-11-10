"""持续身份绑定角色的版本、预算、工具交集及独立宿主回归。"""

import json
import sqlite3
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.contracts import AgentCreate, ModelEvent, ModelTurn, ToolCall
from agent_bot.agent.records import AgentRunStore
from agent_bot.agent.service import AgentService
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.ai.call_records import CallRecordStore
from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.contracts import ModelCreate, ProviderCreate
from agent_bot.ai.credentials import CredentialResolver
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
from agent_bot.autonomy.executor import AutonomyAgentExecutor
from agent_bot.autonomy.service import AutonomyService
from agent_bot.autonomy.store import AutonomyStore


async def setup_binding(store, **policy):
    """真实目录写入隔离SQLite，绑定时不会访问外部模型或平台。"""
    models = AiCatalog(store.params, connect=store.connect)
    provider = await models.create_provider(ProviderCreate(
        name='offline', protocol='openai-chat', base_url='https://offline.invalid/v1',
        credential='offline-test-key', enabled=True,
    ))
    model = await models.create_model(ModelCreate(
        alias='offline', upstream_model='test-model', provider_id=provider.id, enabled=True,
    ))
    agents = AgentCatalog(store.params, connect=store.connect)
    preset = await agents.create_agent(AgentCreate(
        code='helper', name='助手', model_id=model.id, enabled=True,
        system_prompt='角色职责：整理资料', personality_prompt='语气温和', tools=('read_url',),
    ))
    profile = await store.create_profile(ProfileCreate(
        owner=LocalOwner(agent_key='independent', participant_id='human', session_id='local'),
        identity=Identity(name='长期身份', boundaries='不得冒充操作回执'),
        policy=Policy(agent_code='helper', paused=False, allowed_actions=('draft',),
                      input_cost_per_million=1, output_cost_per_million=1,
                      daily_cost_limit=1, **policy),
    ))
    task = await store.create_task(profile['id'], TaskCreate(
        request_id='one', goal='整理目标', steps=(Step(action='draft'),),
    ))
    return agents, preset, model, profile, task


async def test_binding_restores_model_persona_and_keeps_own_identity(store, memories):
    """不再要求重复选择模型；重启恢复绑定，不把模板设定覆盖长期身份。"""
    catalog, _preset, model, profile, _task = await setup_binding(store)
    restored = AutonomyStore(store.params, connect=store.connect, clock=store.clock,
                            secret='offline-autonomy-secret')
    ai = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content='整理完成')))
    service = AutonomyService(restored, memories, ai, agent_catalog=catalog)
    assert await service.run_once(profile['id'])
    request = ai.complete.await_args.args[0]
    assert request.model == model.reference
    assert '角色职责：整理资料' in request.messages[0].content
    assert '语气温和' in request.messages[0].content
    assert '长期身份' in request.messages[0].content
    assert '不得冒充操作回执' in request.messages[0].content
    assert (await restored.get_profile(profile['id']))['identity']['role'] == ''
    assert (await restored.tasks(profile['id']))[0]['status'] == 'succeeded'
    assert 'offline-test-key' not in json.dumps(profile)
    # 主体解除关联之后仍保留记忆域、会话、身份主键。
    current = await store.get_profile(profile['id'])
    changed = await store.update_profile(profile['id'], ProfileUpdate(
        expected_revision=current['revision'],
        policy=Policy.model_validate({**current['policy'], 'agent_code': None}),
    ))
    assert changed['id'] == profile['id'] and changed['owner'] == profile['owner']
    assert changed['agent_binding'] is None


@pytest.mark.parametrize('change', ['role', 'model', 'disable', 'delete'])
async def test_changed_binding_stops_before_model_without_switching(store, memories, change):
    """等待时的角色或模型变化不得被旧任务无提示继承，也不能回落独立模型。"""
    catalog, preset, model, profile, _task = await setup_binding(store)
    with sqlite3.connect(store.params.sqlite_path) as db:
        if change == 'role':
            db.execute("UPDATE agent_bot_agent SET revision=revision+1 WHERE id=?", (preset.id,))
        elif change == 'model':
            db.execute("UPDATE agent_bot_ai_model SET revision=revision+1 WHERE id=?", (model.id,))
        elif change == 'disable':
            db.execute("UPDATE agent_bot_agent SET enabled=0 WHERE id=?", (preset.id,))
        else:
            db.execute("DELETE FROM agent_bot_agent WHERE id=?", (preset.id,))
    ai = SimpleNamespace(complete=AsyncMock())
    service = AutonomyService(store, memories, ai, agent_catalog=catalog)
    assert not await service.run_once(profile['id'])
    row = (await store.tasks(profile['id']))[0]
    assert row['status'] == 'blocked'
    assert row['error_code'] in {'AGENT_BINDING_STALE', 'AGENT_CONFIG_DISABLED',
                                 'AGENT_CONFIG_NOT_FOUND'}
    ai.complete.assert_not_awaited()
    assert (await store.get_profile(profile['id']))['usage']['model_calls'] == 0


async def test_reconfirmation_requires_task_acceptance_and_preserves_identity_snapshot(
    store, clock,
):
    """先确认目录新版本，再逐个接受旧任务；确认操作不覆盖任务的长期身份快照。"""
    _catalog, preset, _model, profile, task = await setup_binding(store)
    with sqlite3.connect(store.params.sqlite_path) as db:
        db.execute('UPDATE agent_bot_agent SET revision=revision+1')
    assert await store.claim(profile['id']) is None
    current = await store.get_profile(profile['id'])
    await store.update_profile(profile['id'], ProfileUpdate(
        expected_revision=current['revision'], confirm_agent_binding=True,
        policy=Policy.model_validate(current['policy']),
    ))
    clock[0] += timedelta(seconds=61)
    assert await store.claim(profile['id']) is None
    row = (await store.tasks(profile['id']))[0]
    assert row['error_code'] == 'AGENT_BINDING_CHANGED'
    await store.decide_task(profile['id'], task['id'], row['revision'], True)
    claim = await store.claim(profile['id'])
    assert claim['identity'] == profile['identity']
    assert claim['agent_binding']['revision'] == preset.revision + 1


async def test_invalid_binding_and_legacy_documents_are_explicit(store):
    """不存在的角色拒绝整笔保存；没有绑定字段的老JSON仍按原独立配置读取。"""
    with pytest.raises(AiError, match='AGENT_CONFIG_NOT_FOUND'):
        await store.create_profile(ProfileCreate(
            owner=LocalOwner(agent_key='bad', participant_id='human', session_id='local'),
            identity=Identity(name='无效'), policy=Policy(agent_code='missing'),
        ))
    assert await store.profiles() == []
    profile = await store.create_profile(ProfileCreate(
        owner=LocalOwner(agent_key='old', participant_id='human', session_id='local'),
        identity=Identity(name='历史身份'),
    ))
    with sqlite3.connect(store.params.sqlite_path) as db:
        value = json.loads(db.execute('SELECT document_json FROM agent_bot_autonomy_profile')
                           .fetchone()[0])
        value.pop('agent_binding')
        value['policy'].pop('agent_code')
        value['policy'].pop('allowed_tools')
        db.execute('UPDATE agent_bot_autonomy_profile SET document_json=?', (json.dumps(value),))
    old = await store.get_profile(profile['id'])
    assert Policy.model_validate(old['policy']).agent_code is None
    assert old['identity']['name'] == '历史身份'


class EmptyConnector:
    """只读本地能力无需远程连接。"""

    @asynccontextmanager
    async def open(self, servers, **kwargs):
        """避免测试访问任何远程MCP。"""
        assert not servers
        yield SimpleNamespace(tools=(), warnings=())


@pytest.mark.parametrize('pause', [False, True])
async def test_bound_draft_runs_real_agent_tool_loop_and_rechecks_pause(store, memories, pause):
    """预算预留两轮；工具仅为宿主与角色交集，暂停发生后不读取网页。"""
    catalog, _preset, _model, profile, _task = await setup_binding(
        store, allowed_tools=('read_url', 'knowledge_search'), max_model_calls_per_day=2,
    )
    calls = []
    reader = SimpleNamespace(read=AsyncMock(return_value=SimpleNamespace(
        url='https://offline.invalid', title='离线', content_type='text/plain',
        content='已核对资料', links=[], truncated=False,
    )))

    class Provider:
        """模拟原生工具协议，所有网页内容来自离线替身。"""

        def validate_options(self, value):
            """接受测试角色采样配置。"""

        async def stream_turn(self, value):
            """首轮选择工具，第二轮引用真实回执。"""
            calls.append(value)
            if len(calls) == 1:
                if pause:
                    await store.pause(profile['id'])
                yield ModelEvent(kind='turn_end', turn=ModelTurn(model='fake', calls=(
                    ToolCall(call_id='read', name='read_url',
                             arguments={'url': 'https://offline.invalid'}),
                )))
            else:
                yield ModelEvent(kind='text_delta', delta='已根据资料整理')
                yield ModelEvent(kind='turn_end', turn=ModelTurn(
                    model='fake', content='已根据资料整理',
                ))

    provider = Provider()
    agent = AgentService(catalog, AgentRunStore(store.params, connect=store.connect),
                         CredentialResolver(), {'openai-chat': provider},
                         ToolRuntime(EmptyConnector(), reader=reader), maximum_context_chars=8000)
    settings = SimpleNamespace(load=lambda: SimpleNamespace(
        config=SimpleNamespace(chat_active_actions_paused=False),
    ))
    ai = SimpleNamespace(complete=AsyncMock())
    executor = AutonomyAgentExecutor(agent, store, settings)
    assert await AutonomyService(store, memories, ai, agent_catalog=catalog,
                                agent_executor=executor).run_once(profile['id'])
    assert {item.name for item in calls[0].tools} == {'read_url'}
    assert len(calls) == (1 if pause else 2)
    if pause:
        reader.read.assert_not_awaited()
    else:
        reader.read.assert_awaited_once()
        assert (await store.tasks(profile['id']))[0]['outputs'] == ['已根据资料整理']
    ai.complete.assert_not_awaited()
    usage = (await store.get_profile(profile['id']))['usage']
    assert usage['model_calls'] == 2
    assert agent.active == 0
    records = CallRecordStore(store.params, connect=store.connect)
    system = await records.list_calls(category='system')
    assert len(system.items) == 1 and system.items[0].type == 'agent'
    assert (await records.get_call(system.items[0].id)).data['call_origin'] == 'autonomy'
    assert not (await records.list_calls(category='conversation')).items


async def test_bound_profile_can_omit_identity_settings(store):
    """绑定后名称来自 Agent，角色人格保持引用，不强迫重复填写身份。"""
    await setup_binding(store)
    created = await store.create_profile(ProfileCreate(
        owner=LocalOwner(agent_key='second', participant_id='human', session_id='second'),
        policy=Policy(agent_code='helper'),
    ))
    assert created['identity']['name'] == '助手'
    assert created['identity']['role'] == ''
    assert created['policy']['agent_code'] == 'helper'
