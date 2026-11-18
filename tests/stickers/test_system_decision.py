"""QQ 表情经宿主系统决策、原队列附件交付，拒绝伪造候选。"""

import base64
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.ai.automatic_decision import (
    AutomaticDecisionService,
    parse_reply_decision,
    parse_sticker_choice,
)
from agent_bot.ai.errors import AiError
from agent_bot.integrations.onebot.queue_processor import ConversationQueueProcessor
from agent_bot.services.conversation_queue import (
    ConversationJob,
    ConversationResult,
    PersistedGeneratedReply,
)
from agent_bot.services.tool_images import capture_tool_images
from stickers.test_service import sticker


@pytest.mark.parametrize('content', [
    '{"id":"b","reason":"伪造的图片"}',
    '{"id":"a","id":null,"reason":"冲突"}',
    '{"id":"a","reason":""}',
    '{"id":"a","reason":"可用","target":"其他群"}',
])
def test_sticker_decision_rejects_unauthorized_or_ambiguous_output(content):
    """决策不能通过虚构 ID、重复字段或额外目标绕过宿主绑定。"""
    with pytest.raises(AiError, match='STICKER_DECISION_INVALID'):
        parse_sticker_choice(content, {'a'})


async def test_reply_decision_uses_system_model_and_allows_explicit_no_image():
    """一次系统调用可不选图，且知识未授权时必须明确给出 null。"""
    item = sticker()
    requests = []

    async def complete(request, *, validate_content):
        """模拟归档前验证的独立普通文本请求。"""
        requests.append(request)
        validate_content('{"id":null,"reason":"本轮应只回复文字","knowledge":null}')

    decision = AutomaticDecisionService(SimpleNamespace(complete=complete), SimpleNamespace(
        chat_auto_decision_enabled=True, chat_auto_decision_model='model:decision',
        chat_auto_decision_timeout_seconds=20,
    ))
    assert await decision.decide_reply(
        context='当前回复比较严肃',
        matches=[{'sticker': item.model_dump(), 'score': 0.9}],
        source=None,
        session_id='qq-session', request_id='qq-request',
    ) == (None, None)
    assert requests[0].model == 'model:decision'
    assert requests[0].request_id == 'reply-decision-qq-request'
    assert [message.role for message in requests[0].messages] == ['system', 'user']
    assert '当前回复比较严肃' in requests[0].messages[1].content


@pytest.mark.parametrize('kind', ['TEXT', 'TOOL_REPLY'])
async def test_qq_processor_registers_system_selected_original_for_queue_delivery(kind):
    """独立决策的真实 ID 读取原件，队列按已绑定会话把原件作为首段发送。"""
    item = sticker()
    data = b'GIF89a-original'
    service = SimpleNamespace(
        search=AsyncMock(return_value={'matches': [
            {'sticker': item.model_dump(), 'score': 0.95},
        ]}),
        store=SimpleNamespace(read=AsyncMock(return_value=(item, data))),
    )
    decision = SimpleNamespace(decide_reply=AsyncMock(return_value=(item.id, None)))

    @asynccontextmanager
    async def lease():
        """测试运行时租约只限制依赖可用的时间。"""
        yield

    processor = object.__new__(ConversationQueueProcessor)
    processor._config_provider = lambda: SimpleNamespace(
        chat_auto_decision_enabled=True, chat_auto_decision_knowledge_enabled=False)
    processor._sticker_service_provider = lambda: service
    processor._chat_service_provider = lambda: SimpleNamespace(
        client=SimpleNamespace(automatic_decision=decision),
    )
    processor._runtime_lease = lease
    processor._receive_queued = None
    processor._outgoing_recorder = None
    processor._bot_provider = lambda _: SimpleNamespace(self_id='12345')
    processor._reply_gateway = SimpleNamespace(send_media_bot=AsyncMock(
        return_value={'message_id': 123456},
    ))
    job = ConversationJob(
        jobId='job', requestId='qq-request', createdAt=1, sessionId='qq-session',
        botId='12345', scene='group', groupId='67890', userId='55555', prompt='你好',
    )
    result = ConversationResult(
        kind=kind, reply=PersistedGeneratedReply(text='好呀', requestId='qq-request'),
        deliveryParts=('好呀',),
    )
    processor._generate = AsyncMock(return_value=result)
    prepared = await processor.generate(job)
    images = SimpleNamespace(items=prepared.tool_images)
    assert len(images.items) == 1
    assert images.items[0].mime_type == 'image/gif'
    assert base64.b64decode(images.items[0].data) == data
    decision.decide_reply.assert_awaited_once()
    assert decision.decide_reply.await_args.kwargs['session_id'] == 'qq-session'
    assert await processor.delivery_count(job, prepared) == 2
    await processor.deliver_part(job, prepared, 0)
    sent = processor._reply_gateway.send_media_bot.await_args.kwargs
    assert sent['scene'] == 'group' and sent['target_id'] == '67890'
    assert sent['segment'].type == 'image'
    assert sent['segment'].data['file'] == 'base64://' + images.items[0].data

    # 无候选时直接跳过表情，不触碰图片原件。
    service.search.return_value = {'matches': []}
    service.store.read.reset_mock()
    with capture_tool_images() as skipped:
        await processor._decide_reply(job, result)
    service.store.read.assert_not_awaited()
    assert decision.decide_reply.await_count == 1
    assert not skipped.items


def test_reply_decision_rejects_unsubstantiated_knowledge_and_extra_targets():
    """合并后仍验证逐字来源，并禁止借知识字段携带伪造发送目标。"""
    source = {'input': '解释原子提交', 'output': 'SQLite支持事务原子提交。'}
    with pytest.raises(AiError, match='REPLY_DECISION_INVALID'):
        parse_reply_decision('''{"id":null,"reason":"不发图","knowledge":{
            "allow":true,"reason":"方法","evidence_excerpt":"未出现的来源",
            "knowledge":{"title":"事务","content":"SQLite支持事务原子提交。","tags":["数据库"]}
        }}''', set(), source)
    with pytest.raises(AiError, match='REPLY_DECISION_INVALID'):
        parse_reply_decision('{"id":null,"reason":"不发图","knowledge":null,"target":"其他群"}',
                             set(), None)


@pytest.mark.parametrize('failure', [
    AiError('AI_TIMEOUT', status_code=504),
    AttributeError('missing decision dependency'),
])
@pytest.mark.parametrize('knowledge_enabled', [False, True])
async def test_qq_reply_survives_optional_decision_failure(
    failure, knowledge_enabled, caplog, monkeypatch,
):
    """正文生成成功后，附加判断及其清理失败也不阻断原队列投递。"""
    item = sticker()
    service = SimpleNamespace(search=AsyncMock(return_value={'matches': [
        {'sticker': item.model_dump(), 'score': 0.9},
    ]}))

    @asynccontextmanager
    async def lease():
        """测试运行时依赖作用域。"""
        yield

    gateway = SimpleNamespace(send_bot_exact_part=AsyncMock())
    processor = object.__new__(ConversationQueueProcessor)
    processor._config_provider = lambda: SimpleNamespace(
        chat_auto_decision_enabled=True, chat_auto_decision_knowledge_enabled=knowledge_enabled,
        chat_active_actions_paused=False, chat_auto_decision_timeout_seconds=30,
    )
    processor._sticker_service_provider = lambda: service
    reviews = SimpleNamespace(
        claim_reply=AsyncMock(return_value={
            'id': 1, 'token': 'claim', 'status': 'completed', 'input': '资料', 'output': '结论',
        }),
        finish=AsyncMock(),
        release_reply=AsyncMock(side_effect=AttributeError('release unavailable')),
    )
    if knowledge_enabled:
        from agent_bot.integrations.onebot import queue_processor

        monkeypatch.setattr(queue_processor, 'KnowledgeReviewStore',
                            lambda *args, **kwargs: reviews)
    processor._chat_service_provider = lambda: SimpleNamespace(client=SimpleNamespace(
        automatic_decision=SimpleNamespace(
            decide_reply=AsyncMock(side_effect=failure),
            service=SimpleNamespace(sessions=SimpleNamespace(params=None, connect=None)),
        ),
    ))
    processor._runtime_lease = lease
    processor._outgoing_recorder = None
    processor._receive_queued = None
    processor._bot_provider = lambda _: SimpleNamespace(self_id='12345')
    processor._reply_gateway = gateway
    job = ConversationJob(
        jobId='auto-failed-decision', requestId='auto-failed-decision', createdAt=1,
        sessionId='qq-session', botId='12345', scene='group', groupId='67890',
        userId='55555', prompt='你好',
    )
    reply = ConversationResult(
        kind='TEXT', reply=PersistedGeneratedReply(text='正文已生成', requestId=job.request_id),
        deliveryParts=('正文已生成',),
    )
    processor._generate = AsyncMock(return_value=reply)
    prepared = await processor.generate(job)
    assert prepared == reply
    assert await processor.delivery_count(job, prepared) == 1
    await processor.deliver_part(job, prepared, 0)
    assert gateway.send_bot_exact_part.await_args.kwargs['reply'].text == '正文已生成'
    assert '回复侧附加决策失败' in caplog.text
    assert type(failure).__name__ in caplog.text
    if knowledge_enabled:
        reviews.finish.assert_awaited_once()
        assert '回复知识来源释放失败' in caplog.text
