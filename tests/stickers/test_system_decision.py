"""当前聊天 Agent 选图；正文与表情图片各用自己的持久投递记录。"""

import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from agent_bot.ai.call_origin import automatic_decision_scope
from agent_bot.ai.call_records import python_record
from agent_bot.ai.chat_errors import ChatAiUnavailableError
from agent_bot.integrations.onebot.queue_processor import ConversationQueueProcessor
from agent_bot.services.conversation_queue import (
    ConversationJob,
    ConversationResult,
    PersistedGeneratedReply,
)
from stickers.test_service import sticker


async def test_sticker_analysis_is_system_ordinary_call():
    """后台识图属于系统调用，不能伪造管理员 Agent 调用。"""
    row = {
        'execution_id': 'a' * 32, 'session_id': 'admin_stickers',
        'request_id': 'sticker-request', 'prompt': '识图', 'content': '{}',
        'created_at': datetime(2026, 11, 18), 'duration_ms': 20,
        'model': 'model', 'status': 'completed',
    }
    async with automatic_decision_scope('sticker_analysis'):
        record = python_record(row, 'ordinary', knowledge_review_enabled=True)
    assert record['type'] == 'ordinary'
    assert record['data']['system_kind'] == 'command'
    assert record['data']['decision_action'] == 'sticker_analysis'
    assert 'knowledge_review' not in record['data']


async def test_model_failure_uses_fixed_reply_without_another_model_call():
    """模型报错使用固定提示，不能再次调用模型解释内部错误。"""
    processor = object.__new__(ConversationQueueProcessor)
    gateway = SimpleNamespace(send_processing_error=AsyncMock())
    processor._reply_gateway = gateway
    processor._bot_provider = lambda _: SimpleNamespace(self_id='12345')
    processor._reply_composer = SimpleNamespace(compose=AsyncMock())
    job = ConversationJob(
        jobId='job', requestId='qq-request', createdAt=1, sessionId='qq-session',
        botId='12345', scene='group', groupId='67890', userId='55555', prompt='你好',
    )
    await processor._deliver_failure(job, ChatAiUnavailableError('model:60 failed'))
    gateway.send_processing_error.assert_awaited_once()
    processor._reply_composer.compose.assert_not_awaited()


async def test_selected_sticker_uses_independent_gateway_without_material_put():
    """原图由图片任务读取，正文生成不等待图片 OneBot 投递。"""
    item, data = sticker(), b'GIF89a-original'
    store = SimpleNamespace(read=AsyncMock(return_value=(item, data)))
    service = SimpleNamespace(store=store)

    @asynccontextmanager
    async def lease():
        """模拟本轮热更新租约。"""
        yield

    processor = object.__new__(ConversationQueueProcessor)
    processor._sticker_service_provider = lambda: service
    processor._runtime_lease = lease
    processor._receive_queued = None
    processor._outgoing_recorder = None
    processor._bot_provider = lambda _: SimpleNamespace(self_id='12345')
    gateway = SimpleNamespace(send_sticker_bot=AsyncMock(), send_media_bot=AsyncMock())
    processor._reply_gateway = gateway
    job = ConversationJob(
        jobId='sticker-job-' + 'b' * 32, requestId='sticker-job-' + 'b' * 32,
        createdAt=1, sessionId='qq-session', botId='12345', scene='group',
        groupId='67890', userId='55555', prompt='[表情消息]', stickerId=item.id,
    )
    result = await processor._generate_sticker(job)
    assert result.kind == 'TOOL_IMAGES'
    assert base64.b64decode(result.tool_images[0].data) == data
    await processor.deliver_part(job, result, 0)
    sent = gateway.send_sticker_bot.await_args.kwargs
    assert sent['target_id'] == job.group_id
    assert sent['segment'].data['file'] == 'base64://' + result.tool_images[0].data
    gateway.send_media_bot.assert_not_awaited()


async def test_sticker_gateway_never_writes_material_library():
    """实际 OneBot 图片发送走无素材引用的持久回执，不复制图库图片。"""
    from nonebot.adapters.onebot.v11 import MessageSegment

    from agent_bot.integrations.onebot.outgoing import DeliveryScope, OutgoingRecorder
    from agent_bot.integrations.onebot.replies import OneBotReplyGateway

    material = SimpleNamespace(put=AsyncMock(), add_category=AsyncMock())
    recorder = OutgoingRecorder(
        service_provider=lambda: None, store_provider=lambda: None,
        materials_provider=lambda: material,
        scope_provider=AsyncMock(return_value=DeliveryScope(
            'session', 'a' * 32, 'request', bot_id='12345', group_id='67890',
        )),
    )

    async def deliver(scope, key, text, ids, sender, *, allow_empty_content):
        """以真实网关发送函数确认平台调用和回执正文。"""
        assert scope.bot_id == '12345' and scope.group_id == '67890'
        assert text == '' and ids == ()
        assert allow_empty_content is True
        return await sender()

    recorder._deliver = deliver
    gateway = object.__new__(OneBotReplyGateway)
    gateway.recorder = recorder
    bot = SimpleNamespace(self_id='12345', send_group_msg=AsyncMock(return_value={
        'message_id': 42,
    }))
    await gateway.send_sticker_bot(
        bot, scene='group', target_id='67890',
        segment=MessageSegment.image('base64://' + base64.b64encode(b'GIF89a').decode()),
    )
    bot.send_group_msg.assert_awaited_once()
    material.put.assert_not_awaited()
    material.add_category.assert_not_awaited()


async def test_body_can_send_while_sticker_platform_send_is_pending():
    """图片平台调用悬挂期间正文仍独立投递，不占用表情队列等待。"""
    processor = object.__new__(ConversationQueueProcessor)
    processor._outgoing_recorder = None
    processor._bot_provider = lambda _: SimpleNamespace(self_id='12345')
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_sticker(*args, **kwargs):
        """模拟图片上传尚未返回平台回执。"""
        started.set()
        await release.wait()

    gateway = SimpleNamespace(send_sticker_bot=AsyncMock(side_effect=slow_sticker),
                              send_bot_exact_part=AsyncMock())
    processor._reply_gateway = gateway
    sticker_job = ConversationJob(
        jobId='sticker-job-' + 'b' * 32, requestId='sticker-job-' + 'b' * 32,
        createdAt=1, sessionId='qq-session', botId='12345', scene='group',
        groupId='67890', userId='55555', prompt='[表情消息]', stickerId='a' * 32,
    )
    image = ConversationResult(kind='TOOL_IMAGES', toolImages=(
        {'mimeType': 'image/gif', 'data': base64.b64encode(b'GIF89a').decode()},
    ))
    body = ConversationResult(kind='TEXT', reply=PersistedGeneratedReply(
        text='你好', requestId='reply',
    ), deliveryParts=('你好',))
    image_task = asyncio.create_task(processor.deliver_part(sticker_job, image, 0))
    try:
        await asyncio.wait_for(started.wait(), 1)
        text_job = ConversationJob(
            jobId='chat-job', requestId='reply', createdAt=1, sessionId='qq-session',
            botId='12345', scene='group', groupId='67890', userId='55555', prompt='你好',
        )
        await asyncio.wait_for(processor.deliver_part(text_job, body, 0), 1)
        gateway.send_bot_exact_part.assert_awaited_once()
        assert not image_task.done()
    finally:
        release.set()
        await image_task
