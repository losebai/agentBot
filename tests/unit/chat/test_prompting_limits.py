"""验证模型请求的字符预算和稳定历史前缀，不裁切当前输入或受信任系统内容。"""

import pytest

from agent_bot.agent.contracts import AgentRequest
from agent_bot.ai.context import GUARDRAIL, format_qq_context
from agent_bot.ai.contracts import TextRequest
from agent_bot.models import ChatContext, ChatMessage
from agent_bot.services.chat.errors import PromptTooLongError
from agent_bot.services.chat.prompting import ChatPromptBuilder
from agent_bot.state import ConversationContext


def test_prompt_builder_drops_oldest_history_to_fit_total_character_budget():
    """系统与当前输入各占 32000 时，真实历史必须从旧到新裁切到 120000 内。"""
    builder = ChatPromptBuilder(system_prompt="system" * 5333 + "sy", max_input_chars=32000)
    current = "current" * 4571 + "use"
    context = ConversationContext(memory="", messages=(
        ChatMessage(role="assistant", content="a" * 32000),
        ChatMessage(role="assistant", content="b" * 32000),
        ChatMessage(role="assistant", content="c" * 16000),
    ))

    messages = builder.messages(current, conversation_context=context)

    assert sum(len(message.content) for message in messages) <= 120000
    assert [message.content for message in messages] == [
        "system" * 5333 + "sy", "b" * 32000, "c" * 16000, current,
    ]
    TextRequest(model="text", session_id="s", request_id="r", prompt=current,
                messages=tuple(messages))


@pytest.mark.parametrize("maximum", [90_000, 240_000])
def test_custom_budget_controls_history_and_allows_more_than_old_limit(maximum):
    """配置预算控制历史裁剪，调大后请求契约不能再按旧常量提前拒绝。"""
    builder = ChatPromptBuilder(
        system_prompt="s" * 30_000, max_input_chars=32_000, max_context_chars=maximum,
    )
    history = tuple(ChatMessage(role="assistant", content=str(i) * 30_000) for i in range(5))
    messages = builder.messages("u" * 30_000, conversation_context=ConversationContext(
        memory="", messages=history,
    ))
    assert len(messages) == (3 if maximum == 90_000 else 7)
    assert sum(len(m.content) for m in messages) <= maximum
    assert messages[0].content == "s" * 30_000 and messages[-1].content == "u" * 30_000
    AgentRequest(prompt="继续", session_id="s", request_id="r", messages=tuple(messages))
    TextRequest(model="local", prompt="继续", session_id="s", request_id="r",
                messages=tuple(messages))


def test_custom_budget_rejects_fixed_content_without_truncating_it():
    """较小预算下保留系统和当前请求，固定内容过大时明确拒绝。"""
    builder = ChatPromptBuilder(system_prompt="系统", max_input_chars=100, max_context_chars=3)
    with pytest.raises(PromptTooLongError, match="3 characters"):
        builder.messages("当前问题")


def test_current_identity_stays_after_history_and_counts_toward_fixed_budget():
    """尾部状态保持系统信任级别，空人设首轮也不会占据可缓存系统前缀。"""
    context = ChatContext(scene="group", botId="90001", groupId="20001", senderId="10001")
    identity = ChatMessage(role="system", content="本轮主体=" + "a" * 64)
    builder = ChatPromptBuilder(system_prompt="", max_input_chars=100)
    history = (ChatMessage(role="user", content="旧问题"),
               ChatMessage(role="assistant", content="旧回答"))
    messages = format_qq_context(builder.messages(
        "当前问题", conversation_context=ConversationContext("摘要", history),
        current_system_messages=(identity,), chat_context=context,
    ), context)
    assert messages[0] == ChatMessage(role="system", content=GUARDRAIL)
    assert tuple(messages[1:3]) == history
    assert messages[-3].current_context and messages[-3].role == "system"
    assert messages[-3].content == identity.content
    assert messages[-2].current_context and messages[-2].content.startswith("本轮处理时间")
    first = format_qq_context(builder.messages(
        "首轮", current_system_messages=(identity,), chat_context=context,
    ), context)
    assert first[0] == messages[0] and first[-2].current_context
    fixed_chars = sum(len(message.content) for message in first)
    smaller = ChatPromptBuilder(
        system_prompt="", max_input_chars=100, max_context_chars=fixed_chars - 1,
    )
    with pytest.raises(PromptTooLongError):
        smaller.messages("首轮", current_system_messages=(identity,), chat_context=context)


def test_fixed_memory_group_system_and_current_are_preserved_when_history_is_removed():
    """固定背景资料保留完整包装和角色，预算不足时只移除旧历史。"""
    builder = ChatPromptBuilder(system_prompt="s" * 32000, max_input_chars=32000)
    context = ConversationContext(memory="memory" * 3000, messages=(
        ChatMessage(role="user", content="old-user" * 4000),
        ChatMessage(role="assistant", content="old-assistant" * 2461),
    ))
    group = "group" * 3600
    current = "u" * 32000
    fixed = builder.messages(current, conversation_context=ConversationContext(
        memory=context.memory, messages=(),
    ), recent_group_context=group)

    actual = builder.messages(current, conversation_context=context, recent_group_context=group)

    assert actual == fixed
    assert len(actual) == 4
    assert actual[0].content == "s" * 32000 and actual[-1].content == current
    assert context.memory in actual[1].content and group in actual[-2].content
    assert sum(len(message.content) for message in actual) <= 120000


@pytest.mark.parametrize("history_turns", [1, 100, 500])
def test_changing_background_and_sender_preserves_system_and_history_prefix(history_turns):
    """独立全局设定和 QQ 规则保持固定前缀，追加历史及改变背景不会挤掉原内容。"""
    builder = ChatPromptBuilder(system_prompt="系统规则", max_input_chars=100)
    history = tuple(
        ChatMessage(role=role, content=f"历史-{index}-{role}", history_request_id=f"old-{index}")
        for index in range(history_turns)
        for role in ("user", "assistant")
    )
    first_qq = ChatContext(scene="group", groupId="20001", senderId="10001")
    first = format_qq_context(builder.messages(
        "问题一", conversation_context=ConversationContext("旧摘要", history),
        recent_group_context="成员甲：早上好", chat_context=first_qq,
    ), first_qq)
    added = (
        ChatMessage(role="user", content="问题一", history_request_id="first"),
        ChatMessage(role="assistant", content="回答一", history_request_id="first"),
    )
    second_qq = ChatContext(scene="group", groupId="20001", senderId="10002")
    second = format_qq_context(builder.messages(
        "问题二", conversation_context=ConversationContext("新摘要", history + added),
        recent_group_context="成员乙：晚上好", chat_context=second_qq,
    ), second_qq)

    prefix_size = 2 + len(history)
    assert first[:prefix_size] == second[:prefix_size]
    assert first[0].content == "系统规则" and first[1].content == GUARDRAIL
    assert tuple(first[2:prefix_size]) == history
    assert tuple(second[2:prefix_size + len(added)]) == history + added
    for messages, memory, group, assistant_count in (
        (first, "旧摘要", "成员甲：早上好", history_turns),
        (second, "新摘要", "成员乙：晚上好", history_turns + 1),
    ):
        assert len(messages) == assistant_count * 2 + 6
        assert memory in messages[-4].content and group in messages[-3].content
        assert [message.role for message in messages[-4:]] == ["user", "user", "system", "user"]
        assert messages[-2].current_context and messages[-2].content.startswith("本轮处理时间")
        # 助手消息均来自已发生的历史，不为背景资料生成虚构确认。
        assert sum(message.role == "assistant" for message in messages) == assistant_count
        TextRequest(model="text", session_id="s", request_id="r", prompt=messages[-1].content,
                    messages=messages)
        AgentRequest(session_id="s", request_id="r", prompt=messages[-1].content,
                     messages=messages)


def test_disabling_history_omits_memory_but_keeps_group_background():
    """单次请求关闭历史时不注入摘要，当前群背景仍作为用户资料置于当前消息前。"""
    builder = ChatPromptBuilder(system_prompt="系统规则", max_input_chars=100)
    messages = builder.messages(
        "当前问题", persist_history=False,
        conversation_context=ConversationContext("不应发送的摘要", (
            ChatMessage(role="assistant", content="不应发送的历史"),
        )), recent_group_context="群成员：当前背景",
    )
    assert [message.role for message in messages] == ["system", "user", "user"]
    assert "群成员：当前背景" in messages[-2].content
    assert messages[-1].content == "当前问题"
    assert "不应发送" not in "".join(message.content for message in messages)


def test_builder_bounds_legacy_history_messages_without_mutating_context():
    """没有日志合并器的调用方也不能把超长历史送入单条 32000 的模型协议。"""
    builder = ChatPromptBuilder(system_prompt="", max_input_chars=32000)
    original = ChatMessage(role="assistant", content="legacy" * 20000,
                           history_request_id="old-request")
    context = ConversationContext(memory="", messages=(original,))

    messages = builder.messages("当前问题", conversation_context=context)

    assert len(messages) == 2
    assert messages[0].role == "assistant" and len(messages[0].content) <= 32000
    assert messages[0].history_request_id == "old-request"
    assert messages[0].content.startswith("legacy" * 100)
    assert context.messages[0].content == "legacy" * 20000
    TextRequest(model="text", session_id="s", request_id="r", prompt="当前问题",
                messages=tuple(messages))


def test_fixed_content_over_total_budget_raises_clear_prompt_error():
    """固定内容自身超限时不能通过静默裁切系统、记忆或当前用户来迁就模型。"""
    builder = ChatPromptBuilder(system_prompt="s" * 32000, max_input_chars=32000)
    context = ConversationContext(memory="m" * 30000, messages=(
        ChatMessage(role="assistant", content="历史可以删除"),
    ))

    with pytest.raises(PromptTooLongError):
        builder.messages("u" * 32000, conversation_context=context,
                         recent_group_context="g" * 30000)


@pytest.mark.parametrize("oversized", ["system", "current", "memory", "group"])
def test_fixed_message_over_individual_limit_is_rejected_without_truncation(oversized):
    """任一固定消息超过模型单条上限均明确报错，不能悄悄丢失当前要求。"""
    builder = ChatPromptBuilder(system_prompt="s" * 32001 if oversized == "system" else "系统",
                                max_input_chars=64000)
    context = ConversationContext(memory="m" * 32001 if oversized == "memory" else "",
                                  messages=())
    current = "u" * 32001 if oversized == "current" else "当前问题"
    group = "g" * 32001 if oversized == "group" else None

    with pytest.raises(PromptTooLongError):
        builder.messages(current, conversation_context=context, recent_group_context=group)


def test_history_with_consecutive_assistants_is_not_trimmed_by_message_count():
    """独立助手事件超过百条时也完整保留，只有字符预算不足才裁切旧历史。"""
    builder = ChatPromptBuilder(system_prompt="", max_input_chars=32000)
    context = ConversationContext(memory="", messages=tuple(
        ChatMessage(role="assistant", content=f"通知-{index}") for index in range(110)
    ))

    messages = builder.messages("当前问题", conversation_context=context)

    assert tuple(messages[:-1]) == context.messages
    assert all(message.role == "assistant" for message in messages[:-1])
    assert messages[-1] == ChatMessage(role="user", content="当前问题")


def test_fixed_messages_within_character_budget_are_not_limited_to_100():
    """固定内容只按字符预算校验，不因消息超过百条而拒绝或删除系统指令。"""
    builder = ChatPromptBuilder(system_prompt="", max_input_chars=32000)
    systems = tuple(ChatMessage(role="system", content=f"系统-{index}") for index in range(100))

    messages = builder.messages("当前问题", system_messages=systems)

    assert tuple(messages[:-1]) == systems
    assert messages[-1] == ChatMessage(role="user", content="当前问题")
    TextRequest(model="text", session_id="s", request_id="r", prompt="当前问题", messages=messages)
    AgentRequest(session_id="s", request_id="r", prompt="当前问题", messages=messages)


def test_qq_source_does_not_displace_history_within_character_budget():
    """来源说明增加系统消息时不按条数挤掉历史，长历史仍保留完整来源边界。"""
    builder = ChatPromptBuilder(system_prompt="", max_input_chars=32000)
    context = ConversationContext(memory="", messages=tuple(
        ChatMessage(role="assistant", content=f"通知-{index}", history_request_id=f"old-{index}")
        for index in range(110)
    ))
    qq = ChatContext(scene="group", groupId="20001", senderId="10001", senderName="bai")
    messages = builder.messages("当前问题", conversation_context=context, chat_context=qq)
    final = format_qq_context(messages, qq)
    assert len(final) == 113
    assert final[0].content == GUARDRAIL
    assert final[1:-2] == context.messages
    assert final[-2].current_context and final[-2].content.startswith("本轮处理时间")
    assert final[-1].content.endswith("当前问题")
    assert len(context.messages) == 110
    AgentRequest(prompt="当前问题", session_id="s", request_id="r", messages=final)
    TextRequest(model="text", session_id="s", request_id="r", prompt="当前问题", messages=final)


def test_qq_source_characters_are_reserved_before_trimming_history():
    """QQ来源及安全说明占用的字符也要计入总预算，只移除最旧历史。"""
    builder = ChatPromptBuilder(system_prompt="s" * 2000, max_input_chars=32000)
    context = ConversationContext(memory="", messages=tuple(
        ChatMessage(role="assistant", content=letter * size)
        for letter, size in (("a", 32000), ("b", 28000), ("c", 28000), ("d", 28000))
    ))
    qq = ChatContext(scene="private", senderId="10001", senderName="bai")
    messages = builder.messages("u" * 2000, conversation_context=context, chat_context=qq)
    final = format_qq_context(messages, qq)
    assert sum(len(m.content) for m in final) <= 120000
    assert messages[0].content == "s" * 2000 and messages[-1].content == "u" * 2000
    assert messages[1].content == "b" * 28000
    AgentRequest(prompt="u" * 2000, session_id="s", request_id="r", messages=final)


def test_qq_global_prompt_at_message_limit_keeps_separate_source_guardrail():
    """全局设定独立传递时允许达到原有单条上限，QQ 来源规则不能被合并或丢弃。"""
    builder = ChatPromptBuilder(system_prompt="s" * 32000, max_input_chars=100)
    qq = ChatContext(scene="private", senderId="10001")
    messages = format_qq_context(builder.messages("当前问题", chat_context=qq), qq)
    assert messages[0].content == "s" * 32000 and messages[0].global_prompt
    assert messages[1].content == GUARDRAIL and not messages[1].global_prompt
    TextRequest(model="text", session_id="s", request_id="r", prompt="当前问题", messages=messages)
    AgentRequest(session_id="s", request_id="r", prompt="当前问题", messages=messages)


@pytest.mark.parametrize("oversized", ["task-system", "current"])
def test_qq_source_cannot_push_fixed_message_over_individual_limit(oversized):
    """来源包装后任务规则或当前问题超限应清晰拒绝，不裁切正文或信任边界。"""
    builder = ChatPromptBuilder(system_prompt="系统", max_input_chars=32000)
    qq = ChatContext(scene="private", senderId="10001", senderName="bai")
    with pytest.raises(PromptTooLongError):
        builder.messages(
            "u" * 32000 if oversized == "current" else "当前问题", chat_context=qq,
            system_messages=(ChatMessage(role="system", content="s" * 32000),)
            if oversized == "task-system" else None,
        )
