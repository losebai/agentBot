"""离线验证共享记忆、模型判断和真实 SQLite 心情更新。"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.agent.errors import AgentError
from agent_bot.ai.automatic_decision import AutomaticDecisionService
from agent_bot.database import database_connector
from agent_bot.evolution.service import EvolutionService
from agent_bot.evolution.store import EvolutionStore
from agent_bot.settings import DatabaseParams
from agent_bot.state import ConversationSourceBinding, current_conversation_source

INIT_SQL = Path('sql/agent_bot_init.sqlite.sql').read_text('utf-8')


async def test_person_state_uses_shared_evidence_and_limits_each_agent_mood(tmp_path):
    """主人双倍、无效评分、事件重放、证据删除和未关联角色均走真实存储。"""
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
            VALUES ('shared','profile','喜欢种花',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,
                    'global','[]','[]'),
                   ('private','profile','私密偏好',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,
                    'user','[]','[]');
        ''')
    params = DatabaseParams(backend='sqlite', sqlite_path=str(path))
    store = EvolutionStore(params, connect=database_connector(params))
    delta = -5

    async def complete(request, *, validate_content):
        """档案模型只收到共享证据；心情模型可以输出需要拒绝的评分。"""
        context = json.loads(request.prompt)['untrusted_context']
        if request.request_id.startswith('person-profile-'):
            assert context == {'memories': ['喜欢种花']}
            assert request.options.max_tokens == 2048
            assert request.options.reasoning_effort == 'none'
            validate_content('{"profile":"喜欢种花。"}')
        else:
            assert context['user'] == '本轮私聊'
            assert request.options.max_tokens == 768
            assert request.options.reasoning_effort is None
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
            learner.after_reply(1, request, ExecutionAuthority(entry='qq'), '已回复')
            await learner.wait_until_idle()
        finally:
            current_conversation_source.reset(token)

    try:
        assert await store.person_state(1) == {'profile': None, 'mood': 80}
        assert await store.agent_mood('one') == 80
        await round_from('one', 'owner')
        assert await store.person_state(1) == {'profile': '喜欢种花。', 'mood': 70}
        assert await store.person_state(2) == {'profile': '喜欢种花。', 'mood': 80}
        assert await store.person_state(None) == {'profile': '喜欢种花。', 'mood': None}
        await round_from('two', 'other')
        await round_from('one', 'owner')
        assert (await store.person_state(1))['mood'] == 65
        delta = 6
        await round_from('invalid', 'owner')
        assert (await store.person_state(1))['mood'] == 65
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("UPDATE chat_tagged_memory SET is_deleted=1 WHERE scope='global'")
        delta = 0
        await round_from('three', 'owner')
        assert await store.person_state(1) == {'profile': None, 'mood': 65}
        await store.change_mood(1, -70, source_key='lower-limit')
        assert (await store.person_state(1))['mood'] == 0
        assert await store.agent_mood('one') == 0
        assert await store.agent_mood('two') == 80
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("UPDATE agent_bot_agent SET enabled=0 WHERE code='two'")
        with pytest.raises(AgentError, match='AGENT_CONFIG_DISABLED'):
            await store.agent_mood('two')
    finally:
        await learner.aclose()
