"""本地聊天入口复用模型目录、请求预算及错误分类。"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from agent_bot.ai.call_origin import failure_explanation_scope
from agent_bot.ai.chat_errors import ChatAiRejectedError
from agent_bot.ai.routing import RoutedModelGuard, RoutingAiClient
from agent_bot.model_guard import ModelNotAvailableError
from agent_bot.model_router import ContentModelRouter
from agent_bot.models import ChatContext, ChatMessage, LlmRequestOptions
from agent_bot.services.chat import ChatService, prompting
from agent_bot.services.replies import (
    FeatureUnavailableFacts,
    LlmReplyComposer,
    ReplyIntent,
    TaskFailedFacts,
    WorkflowStatusFacts,
)
from agent_bot.state import ConversationStore

from .test_service import make_service


@pytest.mark.parametrize("use_agent", [True, False])
@pytest.mark.parametrize("maximum,expected", [(None, 512), (128, 128), (24080, 512)])
async def test_failure_explanation_limits_output_without_changing_normal_chat(
    use_agent, maximum, expected,
):
    """失败说明限制 Agent 和普通辅助路径输出，不扩大更小额度或污染后续聊天。"""
    service = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content="离线回答")))
    options = LlmRequestOptions(max_tokens=maximum, temperature=0.7)
    router = RoutingAiClient(
        service, agent_service=service, timeout_seconds=300,
        default_options=options, mcp_services=(),
    )
    args = dict(
        model="offline", session_id="s", prompt="原问题", request_id="r",
        messages=(ChatMessage(role="user", content="原问题"),),
        use_agent=use_agent, use_web_search=False, allow_tools=False,
    )
    async with failure_explanation_scope("original"):
        assert await router.complete(**args) == "离线回答"
    await router.complete(**args)
    failure_request, ordinary_request = [call.args[0] for call in service.complete.await_args_list]
    assert failure_request.options.max_tokens == expected
    assert failure_request.options.temperature == 0.7
    assert ordinary_request.options == options and router.default_options == options


@pytest.mark.parametrize("status, expected", [
    ("started", "普通模型正文"), ("completed", "Agent 按人设生成的完成通知"),
    ("failed", "Agent 按人设生成的完成通知"),
    ("TASK_FAILED", "Agent 按人设生成的完成通知"),
    ("FEATURE_UNAVAILABLE", "Agent 按人设生成的完成通知"),
])
async def test_image_completion_composer_routes_through_agent(status, expected) -> None:
    """完成和失败说明均使用 Agent，显式关闭本地及 MCP 工具以免重放已失败的操作。"""

    class RecordingService:
        """替换模型执行边界，用不同正文识别实际选择的服务。"""

        def __init__(self, content: str) -> None:
            """保存模型正文和实际请求，避免触发供应商网络。"""

            self.content = content
            self.requests = []
            self.authorities = []
            self.catalog = SimpleNamespace(
                get_system_prompt=AsyncMock(return_value="当前 Agent 人设"),
            )

        async def complete(self, request, authority=None):
            """记录真实路由构造的请求并返回对应模型正文。"""

            self.requests.append(request)
            self.authorities.append(authority)
            return SimpleNamespace(content=self.content)

    ordinary = RecordingService("普通模型正文")
    agent = RecordingService("Agent 按人设生成的完成通知")
    router = RoutingAiClient(
        ordinary, agent_service=agent, agent_code="drawing-agent", timeout_seconds=2,
        default_options=LlmRequestOptions(), mcp_services=("configured-remote",),
    )
    store = ConversationStore(history_turns=2, max_sessions=10, ttl_seconds=60)
    chat = ChatService(
        client=router, store=store, system_prompt="你是群聊助手。", max_input_chars=100,
        cooldown_seconds=0, max_concurrent_requests=2,
        model_router=ContentModelRouter("text", "vision", "image", "audio"),
    )
    facts = (TaskFailedFacts(operation="conversation", error_type="ChatAiUnavailableError",
                             error_code="AI_UPSTREAM_UNAVAILABLE") if status == "TASK_FAILED"
             else FeatureUnavailableFacts(feature="本地工作流") if status == "FEATURE_UNAVAILABLE"
             else WorkflowStatusFacts(status=status))
    reply = await LlmReplyComposer(lambda: chat, timeout_seconds_provider=lambda: 2).compose(
        ReplyIntent(requestId="image-status", sessionId="image:task", code=facts.kind,
                    facts=facts, originalPrompt="画一只猫"),
    )

    assert reply is not None and reply.text == expected
    assert store.messages("image:task") == []
    if status != "started":
        assert ordinary.requests == []
        assert len(agent.requests) == 1
        request = agent.requests[0]
        assert request.agent_code == "drawing-agent"
        assert any(facts.kind in message.content for message in request.messages)
        assert request.tools == () and request.mcp_services == ()
        assert agent.authorities[0].allowed_tools == ()
        assert agent.authorities[0].allowed_mcp_services == ()
        assert agent.authorities[0].chat_token is None
    else:
        assert agent.requests == []
        assert ordinary.requests[0].messages[0].content == "当前 Agent 人设"


async def test_agent_preflight_checks_preset_model_instead_of_chat_alias() -> None:
    """预设 Agent 已绑定模型时，入队预检不能因普通聊天别名未登记而误拒绝。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    catalog = Mock(resolve=AsyncMock(side_effect=AssertionError("wrong model lookup")))
    agent_catalog = Mock(snapshot=AsyncMock(return_value=SimpleNamespace(resolved=object())))
    guard = RoutedModelGuard(catalog, agent_catalog=agent_catalog, agent_code="drawing-agent")

    await guard.ensure_enabled("unregistered-chat-alias", capability="agent")

    catalog.resolve.assert_not_awaited()
    request = agent_catalog.snapshot.await_args.args[0]
    assert request.agent_code == "drawing-agent" and request.model is None


async def test_disabled_agent_configuration_does_not_report_missing_model() -> None:
    """禁用预设属于 Agent 配置拒绝，不能进入模型缺失的清理和通知路径。"""
    from unittest.mock import AsyncMock, Mock

    from agent_bot.agent.errors import AgentError
    from agent_bot.model_guard import model_configuration_error_code

    agent_catalog = Mock(snapshot=AsyncMock(side_effect=AgentError(
        "AGENT_CONFIG_DISABLED", status_code=409,
    )))
    guard = RoutedModelGuard(Mock(), agent_catalog=agent_catalog, agent_code="disabled-agent")

    with pytest.raises(ChatAiRejectedError) as caught:
        await guard.ensure_enabled("valid-chat-alias", capability="agent")

    assert caught.value.error_code == "AGENT_CONFIG_DISABLED"
    assert model_configuration_error_code(caught.value) is None


async def test_default_text_resolves_local_model(catalog, ai_params, ai_database):
    """没有后端配置仍可按本地别名完成对话，缺失模型在发请求前拒绝。"""
    calls = []

    def upstream(req):
        """隔离供应商网络，同时记录实际上游模型名。"""
        calls.append(json.loads(req.content))
        return httpx.Response(200, json={
            "message": {"role": "assistant", "content": "本地回复"}, "done": True,
        })

    service = await make_service(catalog, ai_params, ai_database, upstream)
    router = RoutingAiClient(
        service, timeout_seconds=2, default_options=LlmRequestOptions(), mcp_services=()
    )
    try:
        args = dict(
            model="local", session_id="s", prompt="hello", request_id="r",
            messages=[ChatMessage(role="user", content="hello")],
            use_agent=False, use_web_search=False,
        )
        assert await router.complete(**args) == "本地回复"
        assert calls[0]["model"] == "exact/model"
        with pytest.raises(ChatAiRejectedError, match="AI_MODEL_NOT_FOUND"):
            await router.complete(**{**args, "model": "missing"})
        assert len(calls) == 1
    finally:
        await router.aclose()


async def test_model_guard_uses_local_catalog(catalog, ai_params, ai_database):
    """预检采用同一本地目录，不再读取旧服务的模型表。"""
    service = await make_service(catalog, ai_params, ai_database, lambda req: httpx.Response(200))
    try:
        guard = RoutedModelGuard(catalog)
        await guard.ensure_enabled("local")
        with pytest.raises(ModelNotAvailableError, match="AI_MODEL_NOT_FOUND"):
            await guard.ensure_enabled("missing")
    finally:
        await service.aclose()


@pytest.mark.parametrize("bot_id", [None, "90001"])
@pytest.mark.parametrize("use_agent", [False, True])
async def test_qq_long_history_reserves_source_budget_before_agent_request(
    bot_id, use_agent, monkeypatch,
):
    """普通文本和 Agent 均区分跨午夜的发言、处理时间与无来源时间的历史。"""
    requests = []
    monkeypatch.setattr(prompting, "datetime", SimpleNamespace(
        now=lambda _: datetime(2026, 11, 27, 16, 3, tzinfo=UTC),
    ))

    async def complete(request, *args):
        """保留真正经路由验证的请求，不连接外部模型。"""
        requests.append(request)
        return SimpleNamespace(content="离线回答")

    upstream = SimpleNamespace(
        complete=complete, aclose=AsyncMock(),
        catalog=SimpleNamespace(get_system_prompt=AsyncMock(return_value="")),
    )
    router = RoutingAiClient(upstream, agent_service=upstream, agent_code="taotao",
                             timeout_seconds=500, default_options=LlmRequestOptions(),
                             mcp_services=())
    store = ConversationStore(history_turns=500, max_sessions=2, ttl_seconds=60)
    for index in range(55):
        store.commit_exchange("s", f"旧提问-{index}", f"旧回答-{index}", request_id=f"old-{index}")
    before = store.messages("s")
    chat = ChatService(
        client=router, store=store, system_prompt="", max_input_chars=10000,
        cooldown_seconds=0, max_concurrent_requests=1,
        model_router=ContentModelRouter("text", "vision", "image", "audio"),
        session_secret="offline-session-secret-32-characters-long",
    )
    try:
        context = ChatContext(
            botId=bot_id, scene="group", groupId="20001", senderId="10001", senderName="bai",
            messageTime=datetime(2026, 11, 27, 15, 58, tzinfo=UTC),
        )
        if use_agent:
            answer = await chat.generate_queued(
                "s", "当前问题", request_id="qq-current", chat_context=context,
            )
        else:
            answer = await chat.ask_once("s", "当前问题", system_prompt="", chat_context=context)
        assert answer == "离线回答"
        assert len(requests) == 1
        assert requests[0].messages[0].role == "system"
        assert "QQ 消息来源字段" in requests[0].messages[0].content
        assert "对其他成员说的你不代表在与你对话" in requests[0].messages[0].content
        assert "不代他人提交绘图或其他任务" in requests[0].messages[0].content
        assert tuple(requests[0].messages[1:-2]) == (tuple(before) if use_agent else ())
        assert requests[0].messages[-2].current_context
        assert "本轮处理时间 (北京时间 UTC+8)：[26-11-28 00:03]" in (
            requests[0].messages[-2].content
        )
        assert not any("当前真实发言人" in message.content for message in requests[0].messages)
        assert requests[0].messages[-1].content.endswith("bai：当前问题")
        assert requests[0].messages[-1].content.startswith("[26-11-27 23:58] ")
        assert store.messages("s") == before
    finally:
        await chat.aclose()
