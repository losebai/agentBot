"""分离全局设定与 Agent 人设，保留系统任务、QQ 来源和原有权限边界。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.contracts import AgentCreate, AgentUpdate
from agent_bot.agent.persona import compose_system_prompt
from agent_bot.ai.chat_errors import ChatAiRejectedError
from agent_bot.ai.context import GUARDRAIL
from agent_bot.ai.contracts import ProviderUpdate
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.ai.providers.langchain import LangChainProvider
from agent_bot.ai.routing import RoutingAiClient
from agent_bot.ai.service import AiService
from agent_bot.ai.sessions import AiSessionStore
from agent_bot.models import ChatContext, ChatMessage, LlmRequestOptions
from agent_bot.services.chat.prompting import ChatPromptBuilder
from ai.test_providers import response

from .test_langchain_integration import LocalTools
from .test_model_protocols import body, streamed
from .test_service import service_for


@pytest.fixture
async def system_router(agent_database, agent_params, seeded_model):
    """读取真实 Agent 目录，只替换普通模型和 Agent 执行端口。"""
    catalog = AgentCatalog(agent_params, connect=agent_database.connect)
    agent = await catalog.create_agent(AgentCreate(
        name="当前助手", code="current", model_id=seeded_model[2].id,
        enabled=True, system_prompt="当前 Agent 的人设", tools=("memory",),
    ))
    plain = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content="系统回复")))
    execution = SimpleNamespace(
        catalog=catalog, complete=AsyncMock(return_value=SimpleNamespace(content="图片总结")),
    )
    client = RoutingAiClient(
        plain, agent_service=execution, agent_code="current", timeout_seconds=30,
        default_options=LlmRequestOptions(), mcp_services=(), legacy_system_prompt="旧全局人设",
    )
    return client, plain, execution, catalog, agent


@pytest.mark.parametrize("mode", ["named-agent", "unnamed-agent", "plain"])
@pytest.mark.parametrize("global_prompt", ["全局行为规则\n保持原值", ""])
async def test_qq_responses_payload_separates_global_and_agent_prompts(
    agent_database, agent_params, seeded_model, mode, global_prompt,
):
    """真实 QQ 组装和 SDK 各轮只发送一次全局指令，Agent 人设和 QQ 规则留在 input。"""
    catalog, provider_row, model = seeded_model
    await catalog.update_provider(provider_row.id, ProviderUpdate(
        expected_revision=provider_row.revision, protocol="openai-responses",
    ))
    payloads = []

    def handle(request):
        """拦截最终 HTTP 正文，普通文本和工具轮均不连接模型供应商。"""
        payload = json.loads(request.content)
        payloads.append(payload)
        if not payload.get("stream"):
            return httpx.Response(200, json=response("openai-responses"))
        value = body("openai-responses", tool=len(payloads) == 1)
        if len(payloads) == 1:
            value["output"][1].update(name="lookup", arguments="{}")
        return httpx.Response(200, content=streamed("openai-responses", value))

    adapter = LangChainProvider(
        "openai-responses", transport=httpx.MockTransport(handle), system_prompt=global_prompt,
    )
    service = service_for(agent_database, agent_params, tools=LocalTools())
    service.providers = {"openai-responses": adapter}
    named = mode == "named-agent"
    role, personality = "独立 Agent 角色", "独立 Agent 人格"
    if named:
        await service.catalog.create_agent(AgentCreate(
            name="群聊助手", code="qq-helper", model_id=model.id, enabled=True,
            system_prompt=role, personality_prompt=personality, tools=("lookup",),
        ))
    plain = AiService(
        catalog, AiSessionStore(agent_params, connect=agent_database.connect),
        CredentialResolver(), {"openai-responses": adapter},
    )
    router = RoutingAiClient(
        plain, agent_service=service, agent_code="qq-helper" if named else None,
        timeout_seconds=30, default_options=LlmRequestOptions(), mcp_services=(),
        legacy_system_prompt=global_prompt,
    )
    builder = ChatPromptBuilder(system_prompt=global_prompt, max_input_chars=100)
    protocol = "QQ 回复使用指定格式，媒体结果遵循投递规则"
    messages = builder.messages("当前问题", system_messages=builder.system_messages_with(
        ChatMessage(role="system", content=protocol),
    ))
    try:
        await router.complete(
            model=model.reference, session_id="qq-payload", request_id="qq-payload",
            prompt="当前问题", messages=messages,
            chat_context=ChatContext(scene="group", groupId="20001", senderId="10001"),
            use_agent=mode != "plain", use_web_search=False,
            chat_tools=("lookup",) if mode != "plain" else (),
        )
        assert len(payloads) == (1 if mode == "plain" else 2)
        for payload in payloads:
            assert payload["instructions"] == global_prompt
            system_text = "\n".join(item["content"] for item in payload["input"]
                                    if item.get("role") == "system")
            assert protocol in system_text and system_text.count(GUARDRAIL) == 1
            if global_prompt:
                assert global_prompt not in system_text
            if named:
                assert system_text.count(compose_system_prompt(role, personality)) == 1
            assert "[QQ消息来源]" in json.dumps(payload["input"], ensure_ascii=False)
    finally:
        await adapter.aclose()


@pytest.mark.parametrize("role,personality", [("QQ Agent 角色", "QQ Agent 人格"), ("", "")])
async def test_named_qq_agent_replaces_global_prompt_and_keeps_context(
    agent_database, agent_params, seeded_model, role, personality,
):
    """真实 Agent 各轮只用自己的设定，保留 QQ 边界、任务约束及同文历史与状态。"""
    service = service_for(agent_database, agent_params)
    await service.catalog.create_agent(AgentCreate(
        name="群聊助手", code="qq-helper", model_id=seeded_model[2].id,
        enabled=True, system_prompt=role, personality_prompt=personality, tools=("lookup",),
    ))
    router = RoutingAiClient(
        None, agent_service=service, agent_code="qq-helper", timeout_seconds=30,
        default_options=LlmRequestOptions(), mcp_services=(), legacy_system_prompt="旧全局人设",
    )
    protocol = "QQ 回复使用指定格式"
    task = "只回答本次请求，不重复执行历史任务"
    state = ChatMessage(role="system", content="旧全局人设", current_context=True)
    assert await router.complete(
        model="unused", session_id="qq-session", prompt="当前问题", request_id="qq-agent",
        messages=(
            ChatMessage(role="system", content=" \n旧全局人设\n "),
            ChatMessage(role="system", content=protocol),
            ChatMessage(role="system", content=task),
            ChatMessage(role="user", content="旧全局人设"),
            ChatMessage(role="assistant", content="历史回答"),
            state,
            ChatMessage(role="user", content="当前问题"),
        ),
        chat_context=ChatContext(scene="group", groupId="20001", senderId="10001"),
        use_web_search=False,
    ) == "最终回答"
    calls = service.providers["openai-chat"].calls
    assert len(calls) == 2
    for call in calls:
        fixed = call.messages[0].text
        assert "旧全局人设" not in fixed
        if role:
            assert fixed.count(compose_system_prompt(role, personality)) == 1
        assert protocol in fixed and task in fixed and fixed.count(GUARDRAIL) == 1
        assert any(message.role == "user" and message.text == "旧全局人设"
                   for message in call.messages)
        assert any(message.current_context and message.text == state.content
                   for message in call.messages)
        assert any("[QQ消息来源]" in message.text and message.text.endswith("当前问题")
                   for message in call.messages)


@pytest.mark.parametrize("use_agent", [False, True])
async def test_qq_without_named_agent_preserves_global_prompt(system_router, use_agent):
    """未选择命名 Agent 的普通及工具对话继续使用全局设定和 QQ 来源边界。"""
    client, plain, execution, _, _ = system_router
    client.agent_code = None
    await client.complete(
        model="chat", session_id="s", prompt="当前问题", request_id="qq-global",
        messages=(ChatMessage(role="system", content="旧全局人设"),
                  ChatMessage(role="user", content="当前问题")),
        chat_context=ChatContext(scene="private", senderId="10001"),
        use_agent=use_agent, use_web_search=False,
    )
    request = (execution if use_agent else plain).complete.await_args.args[0]
    assert request.messages[0].content == "旧全局人设\n" + GUARDRAIL


@pytest.mark.parametrize("role", ["新的 Agent 人设", ""])
async def test_system_text_reads_latest_agent_prompt_and_keeps_task(system_router, role):
    """人设更新或明确清空后立即生效；系统任务不重新启用 Agent 工具。"""
    client, plain, execution, catalog, agent = system_router
    await catalog.update_agent(agent.id, AgentUpdate(expected_revision=1, system_prompt=role))
    await client.complete(
        model="chat", session_id="s", prompt="参数无效", request_id="system-1",
        messages=(ChatMessage(role="system", content="旧全局人设"),
                  ChatMessage(role="system", content="只解释确定的校验事实"),
                  ChatMessage(role="user", content="参数无效")),
        use_agent=False, use_web_search=False,
    )
    request = plain.complete.await_args.args[0]
    assert request.model == "chat"
    prompts = [message.content for message in request.messages if message.role == "system"]
    assert prompts == ([role] if role else []) + ["只解释确定的校验事实"]
    execution.complete.assert_not_awaited()


async def test_system_vision_keeps_agent_prompt_without_granting_tools(system_router):
    """引用图片总结保留人设，仍使用独立视觉路由并禁止调用工具。"""
    client, plain, execution, _, _ = system_router
    await client.complete(
        model="vision", session_id="s", prompt="总结图片", request_id="summary-1",
        messages=(ChatMessage(role="system", content="只总结引用内容"),
                  ChatMessage(role="user", content="总结图片")),
        image_urls=("https://gchat.qpic.cn/image",), use_agent=False, use_web_search=False,
    )
    request, authority = execution.complete.await_args.args
    assert request.model == "vision" and request.agent_code is None
    assert request.interaction is False
    assert request.tools == authority.allowed_tools == authority.allowed_mcp_services == ()
    assert [message.content for message in request.messages if message.role == "system"] == [
        "当前 Agent 的人设", "只总结引用内容",
    ]
    plain.complete.assert_not_awaited()


async def test_disabled_current_agent_does_not_fall_back_to_old_prompt(system_router):
    """已配置 Agent 被禁用时明确失败，不能继续使用过时的全局人设。"""
    client, plain, _, catalog, agent = system_router
    await catalog.update_agent(agent.id, AgentUpdate(expected_revision=1, enabled=False))
    with pytest.raises(ChatAiRejectedError, match="AGENT_CONFIG_DISABLED"):
        await client.complete(model="chat", session_id="s", prompt="校验", messages=(),
                              request_id="system-2", use_agent=False, use_web_search=False)
    plain.complete.assert_not_awaited()


@pytest.mark.parametrize("vision", [False, True])
async def test_system_tasks_share_composed_role_and_personality(system_router, vision):
    """普通通知与图片总结读取同一组合设定，任务指令及工具权限保持独立。"""
    client, plain, execution, catalog, agent = system_router
    await catalog.update_agent(agent.id, AgentUpdate(
        expected_revision=agent.revision, personality_prompt="温和简洁",
    ))
    await client.complete(
        model="vision" if vision else "chat", session_id="s", prompt="总结", request_id="persona",
        messages=(ChatMessage(role="system", content="只总结事实"),
                  ChatMessage(role="user", content="总结")),
        image_urls=("https://gchat.qpic.cn/image",) if vision else (),
        use_agent=False, use_web_search=False,
    )
    request = (execution if vision else plain).complete.await_args.args[0]
    assert [message.content for message in request.messages if message.role == "system"] == [
        "【角色设定】\n当前 Agent 的人设\n\n【人格设定】\n温和简洁", "只总结事实",
    ]
    if vision:
        assert request.tools == ()
    else:
        execution.complete.assert_not_awaited()
