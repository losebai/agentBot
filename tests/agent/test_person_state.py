"""离线验证共享记忆、模型判断和真实 SQLite 心情更新。"""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.agent.errors import AgentError
from agent_bot.ai.automatic_decision import AutomaticDecisionService, parse_person_profile
from agent_bot.ai.errors import AiError
from agent_bot.database import database_connector
from agent_bot.evolution.service import EvolutionService
from agent_bot.evolution.store import EvolutionStore
from agent_bot.settings import DatabaseParams
from agent_bot.state import ConversationSourceBinding, current_conversation_source

INIT_SQL = Path('sql/agent_bot_init.sqlite.sql').read_text('utf-8')


@pytest.mark.parametrize('content', [
    '{"profile":"旧格式"}',
    '{"profile":[{"name":"小林","entries":[" "]}]}',
    '{"profile":[{"name":"Lin","entries":["种花"]},{"name":" lin ","entries":["唱歌"]}]}',
])
def test_person_profile_rejects_ambiguous_model_output(content):
    """拒绝旧输出格式、空事实和无法唯一选择的人物。"""
    with pytest.raises(AiError, match='AUTO_DECISION_INVALID'):
        parse_person_profile(content)


async def test_mood_recovers_two_points_per_hour_up_to_eighty(tmp_path):
    """自然恢复在读取时写回数据库，重启和互动都保留低分期间未满一小时的进度。"""
    path = tmp_path / 'mood-recovery.sqlite3'
    clock = [datetime(2026, 11, 28, tzinfo=timezone.utc)]
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(INIT_SQL)
        connection.executescript('''
            INSERT INTO agent_bot_agent(id,code,name,model_id,enabled,description,system_prompt,
                                        tools,max_steps,options,created_at,updated_at)
            VALUES (1,'one','One',1,1,'','','[]',1,'{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP),
                   (2,'two','Two',1,1,'','','[]',1,'{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
        ''')
        connection.execute('INSERT INTO agent_bot_agent_mood VALUES (1,0,?),(2,90,NULL)',
                           (int(clock[0].timestamp()),))
    params = DatabaseParams(backend='sqlite', sqlite_path=str(path))
    store = EvolutionStore(params, connect=database_connector(params), clock=lambda: clock[0])
    clock[0] += timedelta(seconds=3599)
    assert await store.agent_mood('one') == 0
    clock[0] += timedelta(seconds=1)
    assert await store.agent_mood('one') == 2
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(
            'SELECT score,recovery_started_at FROM agent_bot_agent_mood WHERE agent_id=1',
        ).fetchone() == (2, int(clock[0].timestamp()))

    clock[0] += timedelta(minutes=30)
    await store.change_mood(1, -1, source_key='interaction')
    assert (await store.person_state(1))['mood'] == 1
    clock[0] += timedelta(minutes=30)
    reopened = EvolutionStore(params, connect=database_connector(params), clock=lambda: clock[0])
    assert await reopened.agent_mood('one') == 3
    clock[0] += timedelta(hours=37)
    await reopened.change_mood(1, 2, source_key='almost-full')
    started_at = int(clock[0].timestamp())
    clock[0] += timedelta(seconds=3599)
    assert (await reopened.person_state(1))['mood'] == 79
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(
            'SELECT score,recovery_started_at FROM agent_bot_agent_mood WHERE agent_id=1',
        ).fetchone() == (79, started_at)
    clock[0] += timedelta(seconds=1)
    assert (await reopened.person_state(1))['mood'] == 80
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(
            'SELECT score,recovery_started_at FROM agent_bot_agent_mood WHERE agent_id=1',
        ).fetchone() == (80, None)
    assert await reopened.agent_mood('two') == 90
    await reopened.change_mood(1, -3, source_key='new-deficit')
    assert await reopened.agent_mood('one') == 77


async def test_person_state_uses_shared_evidence_and_limits_each_agent_mood(tmp_path):
    """主人倍率与波动上限、无效评分、事件重放和证据删除均走真实存储。"""
    path = tmp_path / 'person-state.sqlite3'
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(INIT_SQL)
        connection.executescript('''
            INSERT INTO agent_bot_agent(id,code,name,model_id,enabled,description,system_prompt,
                                        tools,max_steps,options,created_at,updated_at)
            VALUES (1,'one','One',1,1,'','','[]',1,'{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP),
                   (2,'two','Two',1,1,'','','[]',1,'{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
            INSERT INTO chat_tagged_memory(scope_id,memory_key,content,create_time,update_time,
                                          scope,tags_json,material_ids_json)
            VALUES ('shared','profile','小林喜欢种花，小周在学书法',
                    CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,'global','[]','[]'),
                   ('private','profile','私密偏好',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,
                    'user','[]','[]');
        ''')
    params = DatabaseParams(backend='sqlite', sqlite_path=str(path))
    store = EvolutionStore(params, connect=database_connector(params))
    delta = -3
    calls = []
    people = [{'name': '小林', 'entries': ['喜欢种花。']},
              {'name': '小周', 'entries': ['在学书法。']}]

    async def complete(request, *, validate_content):
        """档案模型只收到共享证据；心情模型可以输出需要拒绝的评分。"""
        context = json.loads(request.prompt)['untrusted_context']
        calls.append(request.request_id)
        if request.request_id.startswith('person-profile-'):
            assert context == {'memories': ['小林喜欢种花，小周在学书法']}
            assert request.options.max_tokens == 2048
            assert request.options.reasoning_effort == 'none'
            validate_content(json.dumps({'profile': people}, ensure_ascii=False))
        else:
            assert context['user'] == '本轮私聊'
            assert request.messages[1].role == 'user'
            assert request.messages[1].content == '喜欢轻松的闲聊。'
            assert request.options.max_tokens == 768
            assert request.options.reasoning_effort is None
            assert '必须在-3至3之间' in request.messages[0].content
            validate_content(json.dumps({'delta': delta}))

    decision = AutomaticDecisionService(SimpleNamespace(complete=complete, aclose=AsyncMock()),
                                       SimpleNamespace(chat_auto_decision_model='offline',
                                                       chat_auto_decision_timeout_seconds=5))
    learner = EvolutionService(store, secret='offline', memories=object(),
                               automatic_decision=decision, superusers=frozenset({'owner'}))
    request = AgentRequest(prompt='本轮私聊', session_id='session', request_id='round')

    async def round_from(event_id: str, user_id: str) -> None:
        """使用真实来源绑定入队，昵称模拟冒充主人。"""
        binding = ConversationSourceBinding('session', {
            'source_kind': 'user', 'platform': 'qq', 'bot_id': 'bot', 'source_event_id': event_id,
            'source_text': '本轮私聊', 'speaker_id': 'owner',
        }, datetime.now(timezone.utc), user_id=user_id)
        token = current_conversation_source.set(binding)
        try:
            learner.after_reply(1, request, ExecutionAuthority(entry='qq'), '已回复',
                                personality_prompt='喜欢轻松的闲聊。')
            await learner.wait_until_idle()
        finally:
            current_conversation_source.reset(token)

    try:
        assert await store.person_state(1) == {'profile': [], 'mood': 80}
        assert await store.agent_mood('one') == 80
        _, evidence = await store.profile_evidence()
        snapshot = json.dumps(evidence, ensure_ascii=False).encode()
        legacy_digest = hashlib.sha256(snapshot).hexdigest()
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute('INSERT INTO agent_bot_person_profile '
                               '(scope_key,content,evidence_digest) VALUES (?,?,?)',
                               ('global', '旧纯文本不含人物归属。', legacy_digest))
        assert await store.person_state(1) == {'profile': None, 'mood': 80}
        assert '共享人物档案' not in await learner.person_context(1)
        await round_from('one', 'owner')
        assert await store.person_state(1) == {'profile': people, 'mood': 77}
        assert await store.person_state(2) == {'profile': people, 'mood': 80}
        assert await store.person_state(None) == {'profile': people, 'mood': None}
        await round_from('two', 'other')
        await round_from('one', 'owner')
        assert sum(call.startswith('person-profile-') for call in calls) == 1
        assert (await store.person_state(1))['mood'] == 74
        delta = -1
        await round_from('owner-small', 'owner')
        assert (await store.person_state(1))['mood'] == 72
        for delta in (-4, 4):
            await round_from(f'invalid-{delta}', 'owner')
            assert (await store.person_state(1))['mood'] == 72
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("UPDATE chat_tagged_memory SET is_deleted=1 WHERE scope='global'")
        delta = 0
        await round_from('three', 'owner')
        assert await store.person_state(1) == {'profile': [], 'mood': 72}
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute('UPDATE agent_bot_agent_mood SET score=1 WHERE agent_id=1')
        await store.change_mood(1, -3, source_key='lower-limit')
        assert (await store.person_state(1))['mood'] == 0
        assert await store.agent_mood('one') == 0
        assert await store.agent_mood('two') == 80
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("UPDATE chat_tagged_memory SET is_deleted=0 WHERE scope='global'")
        enabled_store = learner.store
        learner.store = EvolutionStore(params, connect=database_connector(params),
                                       mood_enabled=False)
        calls.clear()
        await round_from('mood-off', 'owner')
        assert len(calls) == 1 and calls[0].startswith('person-profile-')
        assert await learner.store.person_state(1) == {'profile': people, 'mood': None}
        person = await learner.person_context(1)
        assert '喜欢种花。' in person and '当前心情' not in person
        assert await enabled_store.agent_mood('one') == 0
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("UPDATE agent_bot_agent SET enabled=0 WHERE code='two'")
        with pytest.raises(AgentError, match='AGENT_CONFIG_DISABLED'):
            await store.agent_mood('two')
    finally:
        await learner.aclose()
