"""隔离SQLite验证知识准入、关闭授权、来源去重及决策递归隔离，不访问真实模型。"""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from agent_bot.agent.contracts import RunFinish, RunStart
from agent_bot.agent.records import AgentRunStore
from agent_bot.ai.automatic_decision import AutomaticDecisionService
from agent_bot.ai.call_origin import (
    automatic_decision_action,
    automatic_decision_scope,
    reply_review_request,
)
from agent_bot.ai.call_records import CallRecordStore, json_value
from agent_bot.ai.catalog import AiCatalog
from agent_bot.ai.contracts import ModelCreate, ProviderCreate, SessionWrite, TokenUsage
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.ai.database import query
from agent_bot.ai.errors import AiError
from agent_bot.ai.providers.ollama import OllamaProvider
from agent_bot.ai.providers.transport import ProviderTransport
from agent_bot.ai.service import AiService
from agent_bot.ai.sessions import AiSessionStore
from agent_bot.config import RuntimeConfig
from agent_bot.evolution.store import EvolutionStore
from agent_bot.integrations.onebot.queue_processor import ConversationQueueProcessor
from agent_bot.knowledge.review import Admission, KnowledgeReviewStore, review_once
from agent_bot.knowledge.store import KnowledgeStore
from agent_bot.services.conversation_queue import (
    ConversationJob,
    ConversationResult,
    PersistedGeneratedReply,
)
from agent_bot.settings import SettingsStore


@pytest.fixture
def review_setup(store):
    """持久开关与运行快照使用同一隔离数据库，动作总决策保持关闭。"""
    config = RuntimeConfig(onebot_v11_access_token='o' * 32, chat_session_secret='s' * 32,
                           app_enabled_plugins=[], chat_auto_decision_model='model:1',
                           chat_auto_decision_knowledge_enabled=True)
    settings = SettingsStore(store.params, connect=store.connect, static_config=config)
    settings.initialize(config)
    return SimpleNamespace(config=config, settings=settings,
        reviews=KnowledgeReviewStore(store.params, connect=store.connect),
        records=CallRecordStore(store.params, connect=store.connect),
        sessions=AiSessionStore(store.params, connect=store.connect, knowledge_review_enabled=True),
        knowledge=KnowledgeStore(store.params, connect=store.connect))


async def save_call(
    setup, *, id='a', request_id=None, status='completed', content='SQLite支持事务原子提交。',
):
    """模拟已归档的成功、失败或取消，保留原始用量和错误信息。"""
    await setup.sessions.save(SessionWrite(
        execution_id=id * 32, session_id='private-session', request_id=request_id or id,
        configured_model='model:2', model='original', status=status,
        duration_ms=10, usage=TokenUsage(prompt_tokens=3, completion_tokens=4, total_tokens=7),
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        prompt='说明事务', content=content,
        error_code='AI_TIMEOUT' if status == 'failed' else None,
    ))


def decision(allow=True, **overrides):
    """模型只产出固定结构，许可必须有原始结果中的逐字证据。"""
    value = {'allow': allow, 'reason': '包含有来源的通用知识' if allow else '仅为个人偏好'}
    if allow:
        value.update(knowledge={'title': 'SQLite事务', 'content': 'SQLite支持事务原子提交。',
                                'tags': ['数据库']}, evidence_excerpt='SQLite支持事务原子提交。')
    return json.dumps({**value, **overrides}, ensure_ascii=False)


def fake_model(setup, output, *, before_validate=None):
    """判断本身也模拟归档，确认同一已授权仓储不会递归入队。"""
    async def complete(request, *, validate_content):
        """验证失败前后均保留调用标记，与真实普通模型服务的归档边界一致。"""
        assert automatic_decision_action.get() == 'knowledge_admission'
        assert request.model == 'model:1'
        assert request.request_id.startswith('knowledge-review-')
        assert '个人偏好' in request.messages[0].content
        assert setup.config.chat_auto_speak_llm_prompt not in request.messages[0].content
        if before_validate:
            before_validate()
        validate_content(output)
        await save_call(setup, id='b', content=output)
    return SimpleNamespace(complete=AsyncMock(side_effect=complete))


async def test_accepted_review_adds_once_preserves_original_and_does_not_recurse(review_setup):
    """知识开关独立于动作总决策；后台新增不改原回复，也不产生无限判断链。"""
    setup = review_setup
    assert not setup.config.chat_auto_decision_enabled
    await save_call(setup)
    ai = fake_model(setup, decision())
    assert await review_once(setup.reviews, ai, setup.config)
    page = await setup.knowledge.list()
    assert len(page.items) == 1 and page.items[0].title == 'SQLite事务'
    original = next(row for row in (await setup.records.list_calls()).items
                    if row.request_id == 'a')
    detail = await setup.records.get_call(original.id)
    assert detail.replay_context == 'SQLite支持事务原子提交。'
    assert detail.usage.total_tokens == 7
    assert detail.data['knowledge_review']['knowledge_id'] == page.items[0].id
    assert not await review_once(setup.reviews, ai, setup.config)
    ai.complete.assert_awaited_once()
    assert automatic_decision_action.get() is None


@pytest.mark.parametrize('sticker_enabled', [True, False])
async def test_qq_reply_unifies_sticker_and_knowledge_in_one_decision(
    review_setup, sticker_enabled,
):
    """表情开关独立于知识；QQ 正文只发一次决策且后台不重复领取。"""
    setup = review_setup
    config = setup.config.model_copy(update={'chat_auto_decision_enabled': sticker_enabled})
    outputs = []

    async def complete(request, *, validate_content):
        """离线模型返回合并契约，来源证据必须来自原调用。"""
        outputs.append(request)
        validate_content(json.dumps({
            'id': None, 'reason': '严肃话题无需表情',
            'knowledge': json.loads(decision()),
        }, ensure_ascii=False))

    model = SimpleNamespace(complete=complete, sessions=setup.sessions)
    reply_decision = AutomaticDecisionService(model, config)

    @asynccontextmanager
    async def lease():
        """模拟正常回复使用的运行时租约。"""
        yield

    processor = object.__new__(ConversationQueueProcessor)
    processor._config_provider = lambda: config
    sticker_service = SimpleNamespace(
        search=AsyncMock(return_value={'matches': [{'sticker': {
            'id': 'available', 'name': '示意', 'description': '', 'emotion': '',
            'usage_hint': ''}, 'score': 0.9}]}))
    processor._sticker_service_provider = lambda: sticker_service if sticker_enabled else None
    processor._chat_service_provider = lambda: SimpleNamespace(
        client=SimpleNamespace(automatic_decision=reply_decision))
    processor._runtime_lease = lease
    processor._outgoing_recorder = None
    job = ConversationJob(jobId='job-a', requestId='a', createdAt=1,
                          sessionId='private-session', botId='12345', scene='private',
                          userId='55555', prompt='说明事务')

    async def generate_reply(_job):
        """记录保留回复侧标记，模拟已结束的普通模型调用。"""
        await save_call(setup)
        return ConversationResult(kind='TEXT',
            reply=PersistedGeneratedReply(text='SQLite支持事务原子提交。', requestId='a'),
            deliveryParts=('SQLite支持事务原子提交。',))

    processor._generate = generate_reply
    prepared = await processor.generate(job)
    assert prepared.reply.text == 'SQLite支持事务原子提交。'
    assert len(outputs) == 1 and outputs[0].request_id == 'reply-decision-a'
    if not sticker_enabled:
        sticker_service.search.assert_not_awaited()
    source = next(row for row in (await setup.records.list_calls()).items if row.request_id == 'a')
    review = (await setup.records.get_call(source.id)).data['knowledge_review']
    assert review['status'] == 'accepted'
    assert len((await setup.knowledge.list()).items) == 1
    assert not await review_once(setup.reviews, model, config)


async def test_silent_qq_reply_returns_deferred_source_to_background(review_setup):
    """沉默结果没有回复侧决策时，原调用仍可按独立开关交后台审查。"""
    setup = review_setup
    job = ConversationJob(jobId='job-a', requestId='a', createdAt=1,
                          sessionId='private-session', botId='12345', scene='private',
                          userId='55555', prompt='说明事务')
    model = SimpleNamespace(complete=AsyncMock(), sessions=setup.sessions)
    processor = object.__new__(ConversationQueueProcessor)
    processor._config_provider = lambda: setup.config
    processor._sticker_service_provider = lambda: None
    processor._chat_service_provider = lambda: SimpleNamespace(
        client=SimpleNamespace(automatic_decision=AutomaticDecisionService(model, setup.config)))
    processor._outgoing_recorder = None

    async def generate_silence(_job):
        """原模型有输出记录，但本轮 QQ 不发送文字。"""
        await save_call(setup)
        assert reply_review_request.get() == job.request_id
        assert await setup.reviews.claim(30) is None
        return ConversationResult(kind='SILENT')

    processor._generate = generate_silence
    assert (await processor.generate(job)).kind == 'SILENT'
    model.complete.assert_not_awaited()
    claim = await setup.reviews.claim(30)
    assert claim['output'] == 'SQLite支持事务原子提交。'
    await setup.reviews.finish(claim, error_code='TEST_STOP')


async def test_interrupted_qq_reply_review_expires_to_background(review_setup):
    """宿主重启来不及释放等待标记时，到期来源可重新被后台领取。"""
    setup = review_setup
    token = reply_review_request.set('a')
    try:
        await save_call(setup)
    finally:
        reply_review_request.reset(token)

    def expire(connection):
        """模拟主机在请求退出前崩溃，并推进持久记录的截止时间。"""
        row = query(connection, 'SELECT id,data FROM agent_bot_call_record '
                    'WHERE request_id=%s', ('a',), one=True)
        data = json_value(row['data'])
        data['knowledge_review']['expires_at'] = (
            datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        setup.reviews._save(connection, row['id'], data)

    await setup.reviews.run(expire, write=True)
    claim = await setup.reviews.claim(30)
    assert claim['output'] == 'SQLite支持事务原子提交。'
    await setup.reviews.finish(claim, error_code='TEST_STOP')


async def test_qq_reply_with_multiple_source_calls_reviews_once(review_setup):
    """同轮 Agent 和普通调用只选一个主来源，其余标记已处理避免后台重复花费。"""
    setup = review_setup
    token = reply_review_request.set('a')
    try:
        await save_call(setup, id='a')
        await save_call(setup, id='b', request_id='a')
    finally:
        reply_review_request.reset(token)
    claim = await setup.reviews.claim_reply('private-session', 'a', 30)
    assert claim is not None
    await setup.reviews.finish(claim, admission=Admission(allow=False, reason='无通用知识'))
    rows = (await setup.records.list_calls(session_id='private-session')).items
    statuses = [(await setup.records.get_call(row.id)).data['knowledge_review']['status']
                for row in rows]
    assert sorted(statuses) == ['rejected', 'rejected']
    assert await setup.reviews.claim(30) is None


@pytest.mark.parametrize('output,status,code', [
    (decision(False), 'rejected', None),
    (decision(False, evidence_excerpt='SQLite支持事务原子提交。'), 'rejected', None),
    (decision(False, evidence_excerpt='拒绝时附带的不匹配摘录'), 'rejected', None),
    (decision(False, knowledge={'title': '不应写入', 'content': '不应写入', 'tags': ['测试']}),
     'failed', 'KNOWLEDGE_REVIEW_INVALID'),
    ('not JSON', 'failed', 'KNOWLEDGE_REVIEW_INVALID'),
    ('{"allow":true,"allow":false,"reason":"重复键"}', 'failed', 'KNOWLEDGE_REVIEW_INVALID'),
    (decision(evidence_excerpt='并不存在的证据'), 'failed', 'KNOWLEDGE_REVIEW_INVALID'),
    (decision(allow='true'), 'failed', 'KNOWLEDGE_REVIEW_INVALID'),
    (decision(allow='false', evidence_excerpt='附带摘录'), 'failed', 'KNOWLEDGE_REVIEW_INVALID'),
    (decision(evidence_excerpt=''), 'failed', 'KNOWLEDGE_REVIEW_INVALID'),
])
async def test_rejected_or_invalid_review_never_writes_knowledge(
    review_setup, output, status, code,
):
    """拒绝携带摘录正常结束；矛盾知识、畸形布尔和允许时伪造出处仍拒绝写库。"""
    setup = review_setup
    await save_call(setup)
    assert await review_once(setup.reviews, fake_model(setup, output), setup.config)
    assert not (await setup.knowledge.list()).items
    row = (await setup.records.list_calls(session_id='private-session')).items[-1]
    result = (await setup.records.get_call(row.id)).data['knowledge_review']
    assert result['status'] == status
    if code:
        assert result['error_code'] == code
    else:
        assert result['reason'] == '仅为个人偏好'
        assert 'error_code' not in result
        assert 'evidence_excerpt' not in result
        assert 'knowledge_id' not in result
    assert not await review_once(setup.reviews, fake_model(setup, output), setup.config)


def test_rejected_admission_discards_extra_excerpt():
    """复现拒绝收录却附带摘录的响应，验证摘录从解析结果中清除而非仅跳过写入。"""
    result = Admission.model_validate_json(decision(False, evidence_excerpt='仅供解释的摘录'))
    assert result.allow is False
    assert result.reason == '仅为个人偏好'
    assert result.evidence_excerpt == ''
    assert result.knowledge is None


async def test_model_error_keeps_original_and_does_not_retry(review_setup):
    """模型失败保留错误码，不改变原调用，也不自动再花费一次模型请求。"""
    setup = review_setup
    await save_call(setup, status='failed')
    ai = SimpleNamespace(complete=AsyncMock(side_effect=AiError('AI_TIMEOUT', status_code=504)))
    await review_once(setup.reviews, ai, setup.config)
    assert not await review_once(setup.reviews, ai, setup.config)
    ai.complete.assert_awaited_once()
    row = (await setup.records.list_calls()).items[0]
    detail = await setup.records.get_call(row.id)
    assert detail.status == 'failed'
    assert detail.data['knowledge_review']['error_code'] == 'AI_TIMEOUT'
    assert not (await setup.knowledge.list()).items


async def test_timed_out_review_archives_its_call_without_retry_or_recursion(review_setup, store):
    """真实普通服务超时后保留审核失败记录、来源关联和系统分类，不再次入队。"""
    setup = review_setup
    catalog = AiCatalog(store.params, connect=store.connect)
    provider = await catalog.create_provider(ProviderCreate(
        name='offline', protocol='ollama', base_url='https://offline.invalid', enabled=True,
    ))
    model = await catalog.create_model(ModelCreate(
        upstream_model='offline-review', provider_id=provider.id, enabled=True,
    ))
    config = setup.config.model_copy(update={
        'chat_auto_decision_model': model.reference,
        'chat_auto_decision_timeout_seconds': 0.1,
    })
    sent = []

    async def wait_for_headers(request):
        """仅使用内存传输等待超时，不接触外部模型或真实网关。"""
        sent.append(request)
        await asyncio.Event().wait()

    ai = AiService(catalog, setup.sessions, CredentialResolver(), {
        'ollama': OllamaProvider(ProviderTransport(httpx.MockTransport(wait_for_headers))),
    })
    await save_call(setup)
    original = (await setup.records.list_calls()).items[0]
    try:
        assert await review_once(setup.reviews, ai, config)
        assert not await review_once(setup.reviews, ai, config)
        calls = (await setup.records.list_calls()).items
        assert len(calls) == 2 and len(sent) == 1
        review = next(row for row in calls if row.id != original.id)
        assert review.request_id == f'knowledge-review-{original.id}'
        assert review.status == 'failed' and review.system_kind == 'command'
        detail = await setup.records.get_call(review.id)
        assert detail.data['error_code'] == 'AI_TIMEOUT'
        assert detail.data['call_origin'] == 'automatic_decision'
        assert detail.data['decision_action'] == 'knowledge_admission'
        assert 'knowledge_review' not in detail.data
        source = await setup.records.get_call(original.id)
        assert source.status == 'completed' and source.replay_context == 'SQLite支持事务原子提交。'
        assert source.data['knowledge_review'] == {'status': 'failed', 'error_code': 'AI_TIMEOUT'}
        assert not (await setup.knowledge.list()).items
        assert ai.active_requests == 0
    finally:
        await ai.aclose()


async def test_knowledge_judgment_does_not_block_original_or_next_call(review_setup):
    """审核模型等待期间，原调用已完成且后续调用可独立完成归档。"""
    setup = review_setup
    entered, release = asyncio.Event(), asyncio.Event()

    async def complete(request, *, validate_content):
        """挂起后台审核，验证业务调用没有等待其模型结果。"""
        entered.set()
        await release.wait()
        validate_content(decision(False))

    await save_call(setup)
    task = asyncio.create_task(review_once(setup.reviews,
        SimpleNamespace(complete=AsyncMock(side_effect=complete)), setup.config))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(save_call(setup, id='c'), 5)
        calls = (await setup.records.list_calls()).items
        assert {row.request_id for row in calls} == {'a', 'c'}
        assert all(row.status == 'completed' for row in calls)
        assert not task.done()
        release.set()
        assert await asyncio.wait_for(task, 5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize('field', ['chat_auto_decision_knowledge_enabled',
                                   'chat_active_actions_paused'])
async def test_disabled_or_paused_before_and_during_review_prevents_write(review_setup, field):
    """开始前不调用模型，在途关闭授权也在同一数据库事务中阻止新增。"""
    setup = review_setup
    await save_call(setup)
    value = field == 'chat_active_actions_paused'
    disabled = setup.config.model_copy(update={field: value})
    ai = SimpleNamespace(complete=AsyncMock())
    assert not await review_once(setup.reviews, ai, disabled)
    ai.complete.assert_not_awaited()

    def disable():
        """模拟管理员在模型响应之前热更新授权。"""
        current = setup.settings.load()
        setup.settings.save(current.config.model_copy(update={field: value}),
                            expected_revision=current.revision)

    await review_once(setup.reviews, fake_model(setup, decision(), before_validate=disable),
                      setup.config)
    assert not (await setup.knowledge.list()).items
    row = next(row for row in (await setup.records.list_calls()).items if row.request_id == 'a')
    assert (await setup.records.get_call(row.id)).data['knowledge_review'][
        'error_code'] == 'KNOWLEDGE_REVIEW_DISABLED'


async def test_pending_claim_is_owned_and_cancellation_records_interruption(review_setup):
    """并行宿主只领取一次；取消在途判断必须归还客户端并记录中断。"""
    setup = review_setup
    await save_call(setup)
    claims = await asyncio.gather(setup.reviews.claim(30), setup.reviews.claim(30))
    assert sum(claim is not None for claim in claims) == 1
    await setup.reviews.finish(next(claim for claim in claims if claim), error_code='TEST_STOP')
    await save_call(setup, id='c')
    ai = SimpleNamespace(complete=AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await review_once(setup.reviews, ai, setup.config)
    assert await setup.reviews.claim(30) is None


async def test_admin_agent_calls_are_not_sent_to_knowledge_review(review_setup, store):
    """管理端贴纸识图使用 admin 入口，完成后不得创建知识审核待处理项。"""
    from agent_bot.agent.contracts import RunFinish, RunStart
    from agent_bot.agent.records import AgentRunStore

    runs = AgentRunStore(store.params, connect=store.connect,
                         knowledge_review_enabled=True)
    await runs.begin(RunStart(
        execution_id='f' * 32, session_id='admin_stickers', request_id='sticker-admin',
        entry='admin', model='model:1', prompt='识别贴纸', created_at=datetime.now(),
    ))
    await runs.finish(RunFinish(
        execution_id='f' * 32, status='completed', content='识别完成',
    ))
    detail = await review_setup.records.get_call(
        (await review_setup.records.list_calls(session_id='admin_stickers')).items[0].id,
    )
    assert 'knowledge_review' not in detail.data
    assert await review_setup.reviews.claim(30) is None


async def test_legacy_admin_review_rows_are_skipped(review_setup):
    """历史版本误标的管理端记录不能被新审核 worker 再次消费。"""
    def insert_legacy(connection):
        """只写入审核领取所需的最小历史行，模拟旧版本已归档记录。"""
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO agent_bot_call_record '
                '(session_Id,request_id,type,source,source_id,status,content,data) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                ('admin_stickers', 'sticker-old', 'agent', 'python:agent_bot_agent_run',
                 'legacy-admin', 'completed', '识图结果',
                 '{"entry":"admin","knowledge_review":{"status":"pending"}}'),
            )

    await review_setup.records.run(insert_legacy, write=True)
    assert await review_setup.reviews.claim(30) is None


async def test_claim_uses_status_index_before_locking_one_row(review_setup, monkeypatch):
    """候选查询按两个状态索引定位，实际加锁只按主键读取且避开请求快照大字段。"""
    from agent_bot.knowledge import review

    await save_call(review_setup)
    original = review.query
    plans, locked = [], []

    def inspect(connection, sql, parameters=(), **kwargs):
        """在真实离线数据库上检查执行计划，不依赖查询耗时阈值。"""
        if sql.startswith('SELECT MIN(id)'):
            plans.extend(original(connection, 'EXPLAIN QUERY PLAN ' + sql, parameters))
        if 'FOR UPDATE' in sql:
            locked.append(sql)
        return original(connection, sql, parameters, **kwargs)

    monkeypatch.setattr(review, 'query', inspect)
    assert await review_setup.reviews.claim(30)
    details = [row['detail'] for row in plans]
    assert sum('idx_call_knowledge_review' in detail for detail in details) == 2
    assert not any('SCAN agent_bot_call_record' in detail for detail in details)
    assert len(locked) == 1 and 'WHERE id=%s FOR UPDATE' in locked[0]
    assert 'request_context' not in locked[0] and 'SELECT *' not in locked[0]


async def test_claim_rechecks_candidate_finished_before_lock(review_setup, monkeypatch):
    """两阶段查询之间若候选已收尾，不能重新领取或覆盖终态。"""
    from agent_bot.knowledge import review

    await save_call(review_setup)
    original = review.query

    def finish_candidate(connection, sql, parameters=(), **kwargs):
        """在候选读取后改变真实记录，重现锁内看到更新状态的竞争边界。"""
        result = original(connection, sql, parameters, **kwargs)
        if sql.startswith('SELECT MIN(id)') and result['id'] is not None:
            with connection.cursor() as cursor:
                cursor.execute('UPDATE agent_bot_call_record SET data=%s WHERE id=%s',
                               ('{"knowledge_review":{"status":"rejected"}}', result['id']))
        return result

    monkeypatch.setattr(review, 'query', finish_candidate)
    assert await review_setup.reviews.claim(30) is None
    source = (await review_setup.records.list_calls()).items[0]
    assert (await review_setup.records.get_call(source.id)).data['knowledge_review'] == {
        'status': 'rejected',
    }


async def test_only_opted_in_terminal_calls_enqueue_and_agent_finishes_enqueue(review_setup, store):
    """默认关闭、取消和决策调用不入队；Agent成功终态与普通调用一样授权判断。"""
    setup = review_setup
    setup.sessions.knowledge_review_enabled = False
    await save_call(setup)
    setup.sessions.knowledge_review_enabled = True
    await save_call(setup, id='c', status='cancelled')
    async with automatic_decision_scope('execute_task'):
        await save_call(setup, id='d')
    assert await setup.reviews.claim(30) is None
    runs = AgentRunStore(store.params, connect=store.connect, knowledge_review_enabled=True)
    await runs.begin(RunStart(execution_id='e' * 32, session_id='s', request_id='r',
                             entry='qq', model='m', prompt='说明事务',
                             created_at=datetime.now()))
    assert await setup.reviews.claim(30) is None
    await runs.finish(RunFinish(execution_id='e' * 32, status='completed', content='结果'))
    claim = await setup.reviews.claim(30)
    assert claim['input'] == '说明事务' and claim['output'] == '结果'


async def test_evolution_queues_actual_changes_without_affecting_traits(review_setup, store, clock):
    """三次真实反馈产生一档变化和一个待判断来源，未变化的观察不花模型调用。"""
    evolution = EvolutionStore(store.params, connect=store.connect, clock=lambda: clock[0],
                               knowledge_review_enabled=True)
    for index in range(3):
        result = await evolution.observe(None, subject_key='human', source_key=f'feedback-{index}',
                                         text='以后请简洁一点', observed_at=clock[0])
    assert any(result['traits'].values())
    claim = await review_setup.reviews.claim(30)
    assert claim['source'] == 'python:agent_bot_evolution_record'
    assert '以后请简洁一点' in claim['input']
    await review_setup.reviews.finish(claim, error_code='TEST_STOP')
    assert await review_setup.reviews.claim(30) is None


def test_knowledge_review_requires_model_but_does_not_enable_action_decisions():
    """知识判断可独立开启，但不能缺少显式配置的自主决策模型。"""
    secrets = {'onebot_v11_access_token': 'o' * 32, 'chat_session_secret': 's' * 32}
    with pytest.raises(ValidationError):
        RuntimeConfig(**secrets, chat_auto_decision_knowledge_enabled=True)
    config = RuntimeConfig(**secrets, chat_auto_decision_knowledge_enabled=True,
                           chat_auto_decision_model='model:1')
    assert not config.chat_auto_decision_enabled


async def test_autonomy_worker_owns_and_cancels_review_background(review_setup, store, monkeypatch):
    """无人对话时也启动知识后台，宿主退出必须结束判断后再释放连接池。"""
    from agent_bot.autonomy import worker

    entered, stopped = asyncio.Event(), asyncio.Event()

    async def reviews(*args, **kwargs):
        """模拟空闲常驻判断任务，取消应由所属智能体负责。"""
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(worker, 'serve_reviews', reviews)
    monkeypatch.setattr(worker, 'load_bootstrap_config', lambda: object())
    monkeypatch.setattr(worker, 'database_params', lambda _: store.params)
    monkeypatch.setattr(worker, 'load_startup_settings', lambda _: review_setup.settings.load())
    task = asyncio.create_task(worker.serve())
    try:
        await asyncio.wait_for(entered.wait(), 5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert stopped.is_set()


async def test_learning_records_only_paginate_accepted_sources_without_exposing_content(
    review_setup,
):
    """混合判断先过滤再统计与分页，未收录状态和私人正文不能进入成功学习列表。"""
    from agent_bot.knowledge.review import Admission

    setup = review_setup
    for id in ('a', 'c', 'd', 'e', 'f'):
        await save_call(setup, id=id)
    claim = await setup.reviews.claim(30)
    reviewing = await setup.reviews.records()
    assert reviewing == {'items': [], 'total': 0, 'summary': {'accepted': 0}}
    await setup.reviews.finish(claim, error_code='AI_TIMEOUT')
    claim = await setup.reviews.claim(30)
    await setup.reviews.finish(claim, admission=Admission(allow=False, reason='无通用知识'))
    for reason in ('来源包含通用方法', '来源佐证通用方法'):
        claim = await setup.reviews.claim(30)
        await setup.reviews.finish(claim, admission=Admission.model_validate_json(
            decision(reason=reason)))
    first, second = await asyncio.gather(setup.reviews.records(limit=1),
                                        setup.reviews.records(page=2, limit=1))
    assert first['total'] == second['total'] == 2
    assert first['summary'] == second['summary'] == {'accepted': 2}
    assert len(first['items']) == len(second['items']) == 1
    assert not ({item['id'] for item in first['items']} & {item['id'] for item in second['items']})
    assert first['items'][0]['id'] > second['items'][0]['id']
    assert first['items'][0]['review']['reason'] == '来源佐证通用方法'
    assert second['items'][0]['review']['reason'] == '来源包含通用方法'
    knowledge = (await setup.knowledge.list()).items
    assert len(knowledge) == 1
    for item in first['items'] + second['items']:
        assert item['review']['status'] == 'accepted'
        assert item['review']['knowledge_id'] == knowledge[0].id
        assert set(item['review']) == {'status', 'reason', 'knowledge_id'}
    assert 'input' not in first['items'][0] and 'content' not in first['items'][0]
    assert (await setup.reviews.records(page=3, limit=1))['items'] == []


async def test_failed_identity_does_not_starve_other_profiles(review_setup, store, monkeypatch):
    """常驻轮询隔离单个身份错误，后续身份同轮仍有机会收集演进证据。"""
    from agent_bot.autonomy import worker
    from agent_bot.autonomy.contracts import Identity, LocalOwner, Policy, ProfileCreate

    for name in ('first', 'second'):
        await store.create_profile(ProfileCreate(
            owner=LocalOwner(agent_key=name, participant_id='human', session_id=name),
            identity=Identity(name=name), policy=Policy(paused=False, allowed_actions=()),
        ))
    expected = [profile['id'] for profile in await store.profiles()]
    visits, reached = [], asyncio.Event()

    async def run_once(service, id):
        """首个身份产生真实业务错误码，后一个身份通知测试完成本轮观察。"""
        visits.append(id)
        if id == expected[0]:
            raise AiError('MODEL_PRICE_OR_SELECTION_REQUIRED')
        reached.set()

    async def wait_reviews(*args, **kwargs):
        """独立知识判断休眠，不允许测试请求外部模型。"""
        await asyncio.Event().wait()

    monkeypatch.setattr(worker, 'serve_reviews', wait_reviews)
    monkeypatch.setattr(worker.AutonomyService, 'run_once', run_once)
    monkeypatch.setattr(worker, 'load_bootstrap_config', lambda: object())
    monkeypatch.setattr(worker, 'database_params', lambda _: store.params)
    monkeypatch.setattr(worker, 'load_startup_settings', lambda _: review_setup.settings.load())
    # 与测试已创建身份保持相同命名空间，生产配置密钥不参与隔离用例。
    real_store = worker.AutonomyStore
    monkeypatch.setattr(worker, 'AutonomyStore', lambda params, **kwargs: real_store(
        params, **{**kwargs, 'secret': 'offline-autonomy-secret'}))
    task = asyncio.create_task(worker.serve())
    try:
        await asyncio.wait_for(reached.wait(), 5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert visits == expected
