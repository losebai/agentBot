"""自动决策配置和记忆副作用使用隔离替身验证。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    MessageSegment,
    PrivateMessageEvent,
)
from nonebot.exception import FinishedException
from pydantic import ValidationError
from tests.unit.test_plugin_settings import valid_config

from agent_bot.ai.errors import AiError
from agent_bot.models import ChatContext
from agent_bot.services.chat.memory import ChatMemoryCompressor
from agent_bot.services.tagged_memory import (
    MemoryArguments,
    MemoryIdentity,
    MemorySession,
    MemorySourceError,
)
from agent_bot.state import ConversationTurn, MemoryCompression


def test_enabled_requires_model_and_supersedes_legacy_speech_dependency():
    """新总开关要求模型，旧发言后端缺少配置不妨碍总决策启用。"""
    assert not valid_config().chat_auto_decision_enabled
    with pytest.raises(ValidationError, match="independent decision model"):
        valid_config(chat_auto_decision_enabled=True)
    config = valid_config(chat_auto_decision_enabled=True, chat_auto_decision_model="model:1",
        chat_auto_speak_enabled=True, chat_auto_speak_bot_id="90001",
        chat_auto_speak_groups=["10001"], chat_auto_speak_mcp_code=None,
        chat_group_recent_context_enabled=True)
    assert config.chat_auto_decision_model == "model:1"
    values = config.model_dump(exclude={"onebot_v11_access_token", "chat_session_secret"})
    values["chat_auto_decision_enabled"] = False
    with pytest.raises(ValidationError, match="registered MCP code"):
        valid_config(**values)


@pytest.mark.parametrize("seconds", [0, -1, 301, float("nan"), float("inf")])
def test_decision_timeout_is_bounded(seconds):
    """无效超时不能导致后台动作无限等待。"""
    with pytest.raises(ValidationError):
        valid_config(chat_auto_decision_timeout_seconds=seconds)


@pytest.mark.parametrize("answer", [False, AiError("AI_TIMEOUT", status_code=504)])
async def test_memory_summary_denial_or_error_does_not_generate_or_write(answer):
    """拒绝和错误保留原事件，不能被当成成功空摘要覆盖现有记忆。"""
    decide = AsyncMock(return_value=answer if isinstance(answer, bool) else None,
                       side_effect=answer if isinstance(answer, Exception) else None)
    client, store = SimpleNamespace(complete=AsyncMock()), SimpleNamespace(apply_memory=Mock())
    compressor = ChatMemoryCompressor(client=client, store=store, model_router=Mock(),
        max_tokens=512, automatic_decision=SimpleNamespace(allows=decide))
    compression = MemoryCompression(session_id="s", revision=1, previous_memory="原有记忆",
        turns=(ConversationTurn(user="新事实", assistant="收到"),), generation_id="g")
    if isinstance(answer, Exception):
        with pytest.raises(AiError):
            await compressor.compress(compression)
    else:
        await compressor.compress(compression)
    client.complete.assert_not_awaited()
    store.apply_memory.assert_not_called()


async def test_memory_source_is_checked_before_decision_and_denial_keeps_store_unchanged():
    """不可信写入不计费；许可拒绝后不访问数据库，读取也不请求决策。"""
    decision = SimpleNamespace(allows=AsyncMock(return_value=False))
    store = SimpleNamespace(execute=Mock(return_value="read-result"))
    identity = MemoryIdentity(bot_id="bot", user_id="user", session_id="s",
                              source_text="我喜欢茶", source_event_id="event")
    session = MemorySession(store, identity, automatic_decision=decision)
    invalid = MemoryArguments(action="save", scope="user", key="drink", content="喜欢茶",
        tags=("偏好",), source_excerpt="我喜欢咖啡", retention_reason="stable_preference")
    with pytest.raises(MemorySourceError):
        await session.execute(invalid)
    decision.allows.assert_not_awaited()
    denied = await session.execute(invalid.model_copy(update={"source_excerpt": "我喜欢茶"}))
    assert denied.status == "unchanged"
    store.execute.assert_not_called()
    assert await session.execute(MemoryArguments(action="tags")) == "read-result"
    decision.allows.assert_awaited_once()


@pytest.mark.parametrize("keyword", [False, True])
@pytest.mark.parametrize("allowed", [True, False])
async def test_direct_replies_check_permission_without_automatic_decision(
    chat_plugin, monkeypatch, keyword, allowed,
):
    """关键词与明确呼叫先检查权限，决策服务超时也不影响获准的直接回复。"""
    config = valid_config(chat_auto_decision_enabled=True, chat_auto_decision_model="model:1")
    monkeypatch.setattr(chat_plugin, "plugin_config", config)
    monkeypatch.setattr(chat_plugin, "_is_authorized", AsyncMock(return_value=allowed))
    gate = SimpleNamespace(allows=AsyncMock(side_effect=AiError("AI_TIMEOUT", status_code=504)))
    monkeypatch.setattr(chat_plugin.ai_client, "automatic_decision", gate)
    monkeypatch.setattr(chat_plugin._conversation_handler, "_recent_context_provider",
                        AsyncMock(return_value="近期消息"))
    monkeypatch.setattr(chat_plugin.chat_service, "history_generation",
                        AsyncMock(return_value="a" * 32))
    record = AsyncMock()
    monkeypatch.setattr(chat_plugin._conversation_handler, "record_no_reply", record)
    event = SimpleNamespace(is_tome=lambda: True, get_plaintext=lambda: "当前消息",
                            original_message=Message("当前消息"), user_id=10001)
    monkeypatch.setattr(chat_plugin._conversation_handler, "_session_id_provider",
                        lambda bot, event: "s")
    finish = AsyncMock()
    monkeypatch.setattr(chat_plugin._reply_service, "finish_matcher", finish)
    natural = AsyncMock()
    monkeypatch.setattr(chat_plugin._conversation_handler, "natural_chat", natural)
    monkeypatch.setattr(chat_plugin._conversation_handler, "_chat_context_provider",
                        AsyncMock(return_value=ChatContext(scene="private", botId="90001",
                                                          senderId="10001")))
    monkeypatch.setattr(chat_plugin._conversation_handler, "_llm_user_name_provider",
                        lambda _: None)
    monkeypatch.setattr(chat_plugin._conversation_handler, "_current_user_name_provider",
                        lambda _: "测试用户")
    if keyword:
        await chat_plugin.handle_keyword_at_reply(SimpleNamespace(self_id="90001"), event,
            {chat_plugin._KEYWORD_REPLY_STATE_KEY: "关键词答复"})
    else:
        await chat_plugin.handle_natural_chat(SimpleNamespace(self_id="90001"), event)
    gate.allows.assert_not_awaited()
    chat_plugin.conversation_queue.enqueue.assert_not_awaited()
    assert finish.await_count == int(keyword and allowed)
    assert natural.await_count == int(not keyword and allowed)
    record.assert_not_awaited()


async def test_hot_runtime_shares_decision_with_jobs_memory_and_proactive_speech(chat_plugin):
    """新配置快照只建一个总决策实例，发言不再调用旧 Laya 入口。"""
    current = chat_plugin._runtime_state
    values = current.config.model_dump()
    values.update(chat_auto_decision_enabled=True, chat_auto_decision_model="model:7",
        chat_auto_speak_enabled=True, chat_auto_speak_bot_id="90001",
        chat_auto_speak_groups=["10001"], chat_auto_speak_mcp_code=None,
        chat_group_recent_context_enabled=True)
    config = type(current.config).model_validate(values)
    replacement = chat_plugin._build_runtime_state(config, current)
    try:
        gate = replacement.ai_client.automatic_decision
        assert gate.config.chat_auto_decision_model == "model:7"
        assert replacement.auto_speak_service._decision_client is gate
        assert replacement.auto_speak_service._decision_backend == "llm"
        assert replacement.ai_client.job_service.automatic_decision is gate
    finally:
        await chat_plugin._close_runtime_state(replacement)


@pytest.mark.parametrize("text", ["123", "你好", "桃桃"])
@pytest.mark.parametrize("trigger", ["private", "at", "nickname"])
async def test_direct_chat_enqueues_without_reply_decision(
    chat_plugin, monkeypatch, text, trigger,
):
    """私聊、真实 At 和名称呼叫直接入队，决策模型异常不阻塞或丢失短消息。"""
    config = valid_config(chat_auto_decision_enabled=True, chat_auto_decision_model="model:1",
                          nickname={"桃桃"})
    gate = SimpleNamespace(allows=AsyncMock(side_effect=AiError("AI_TIMEOUT", status_code=504)))
    service = SimpleNamespace(client=SimpleNamespace(
                                  automatic_decision=gate,
                                  current_agent_name=AsyncMock(return_value="桃桃")),
                              prepare_queued=lambda prompt: prompt, validate_queued=AsyncMock(),
                              history_generation=AsyncMock(return_value="a" * 32),
                              record_no_reply=AsyncMock())
    handler = chat_plugin._conversation_handler
    monkeypatch.setattr(chat_plugin, "plugin_config", config)
    monkeypatch.setattr(chat_plugin, "_is_authorized", AsyncMock(return_value=True))
    monkeypatch.setattr(handler, "_chat_service_provider", lambda: service)
    monkeypatch.setattr(handler, "_recent_context_provider", AsyncMock(return_value=None))
    monkeypatch.setattr(handler, "_session_id_provider", lambda bot, event: "short-message-session")
    monkeypatch.setattr(handler, "_available_tools_provider", lambda event: ())
    monkeypatch.setattr(handler, "_message_counter_provider",
                        lambda: SimpleNamespace(try_consume=lambda user: True))
    group = trigger != "private"
    monkeypatch.setattr(handler, "_chat_context_provider", AsyncMock(return_value=ChatContext(
        scene="group" if group else "private", botId="90001", senderId="10001",
        groupId="20001" if group else None)))
    monkeypatch.setattr(handler, "_group_members_loader", AsyncMock(return_value=[
        {"user_id": 90001, "card": "桃桃", "nickname": "QQ桃桃"},
    ]))
    monkeypatch.setattr(chat_plugin.natural_chat, "finish",
                        AsyncMock(side_effect=FinishedException))
    message = (Message([MessageSegment.at(90001), MessageSegment.text(" " + text)])
               if trigger == "at" else Message("桃桃 " + text if group else text))
    values = dict(time=1800000000, self_id=90001, post_type="message", user_id=10001,
        message_id=1, message=message, original_message=message.copy(), raw_message=str(message),
        font=0, sender={"user_id": 10001, "nickname": "测试用户"}, to_me=trigger != "nickname")
    event = (GroupMessageEvent(**values, message_type="group", sub_type="normal", group_id=20001)
             if group else PrivateMessageEvent(**values, message_type="private", sub_type="friend"))
    assert await chat_plugin._targets_natural_chat(event)
    with pytest.raises(FinishedException):
        await chat_plugin.handle_natural_chat(SimpleNamespace(self_id="90001"), event)
    queued = chat_plugin.conversation_queue.enqueue.await_args.args[0]
    assert queued.prompt == ("桃桃 " + text if group else text)
    assert queued.scene == ("group" if group else "private")
    assert queued.session_id == "short-message-session"
    service.validate_queued.assert_awaited_once()
    gate.allows.assert_not_awaited()
    service.record_no_reply.assert_not_awaited()
