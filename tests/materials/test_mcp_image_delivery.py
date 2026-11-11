"""真实回环 MCP 截图经素材读取、持久队列和 QQ 网关离线投递。"""

import base64
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from agent.mcp_server import peer
from agent.test_mcp import server
from agent.test_mcp_images import screenshot_result
from agent.test_model_protocols import model_call
from agent_bot.agent.contracts import (
    AgentRequest,
    ExecutionAuthority,
    ModelEvent,
    ModelTurn,
    ToolCall,
    TurnMessage,
)
from agent_bot.agent.engine import AgentEngine, PreparedRun
from agent_bot.agent.errors import AgentError
from agent_bot.agent.mcp.client import McpConnector
from agent_bot.agent.mcp.credentials import McpCredentials
from agent_bot.agent.model_routing import AgentModelRouter
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.config import RuntimeConfig
from agent_bot.integrations.onebot.outgoing import DeliveryScope, OutgoingRecorder
from agent_bot.integrations.onebot.replies import OneBotReplyGateway
from agent_bot.materials.contracts import MaterialSearchArguments
from agent_bot.media.contracts import MediaOwner, MediaScope
from agent_bot.media.errors import MediaError
from agent_bot.memory_store import ConversationMemoryPolicy, MySqlConversationMemoryStore
from agent_bot.model_router import ContentModelRouter
from agent_bot.sent_messages import SentMessageStore
from agent_bot.services.chat import ChatService
from agent_bot.services.chat_tools import ChatToolContext, ChatToolError
from agent_bot.services.conversation_queue import ConversationJob, ConversationResult
from agent_bot.services.tool_images import capture_tool_images, current_tool_images
from materials.test_outgoing_pipeline import (
    legacy_material_database as legacy_material_database,
)
from materials.test_outgoing_pipeline import (
    make_pipeline_processor,
)
from materials.test_outgoing_pipeline import (
    material_database as material_database,
)
from materials.test_outgoing_pipeline import (
    materials as materials,
)


def image_id(result):
    """只读取宿主附加的真实素材回执，不从远端文字或本地路径猜测身份。"""
    body = result.content.split("[本轮工具图片素材]\n", 1)[1].splitlines()[0]
    return json.loads(body)["materials"][0]["id"]


def execution(url, *, session_id="s", entry="qq", configured=True, authorized=True,
              token=True, context_session=None, expired=False):
    """提供真实策略所需的请求快照，QQ 令牌解析之外的运行时和存储保持生产实现。"""
    request = AgentRequest(prompt="桃桃，你截个图发我", session_id=session_id, request_id="request")
    scope = MediaScope(owner=MediaOwner(entry=entry, session_id=session_id),
                       execution_id="a" * 32, execution_kind="agent")
    snapshot = SimpleNamespace(
        mcps=(server(url, allowed_tools=("Screenshot",)),),
        agent=SimpleNamespace(tools=("material_get",) if configured else ()),
    )
    authority = ExecutionAuthority(
        entry=entry, allowed_tools=("material_get",) if authorized else (),
        allowed_mcp_services=("docs",), chat_token=SecretStr("offline") if token else None,
    )
    context = ChatToolContext(
        session_id=context_session or session_id, user_id="12345", allowed_tools=frozenset(),
        deadline_at=time.monotonic() - 1 if expired else None,
    )
    return request, scope, snapshot, authority, SimpleNamespace(
        context=AsyncMock(return_value=context),
    )


@pytest.mark.parametrize("scene", ["private", "group"])
@pytest.mark.parametrize("send_requested,platform_fails", [
    (False, False), (True, False), (True, True),
])
async def test_screenshot_material_reaches_qq_only_after_explicit_read(
    material_database, materials, scene, send_requested, platform_fails,
):
    """窗口枚举为空仍能发出有效截图；只观察不发送，发送失败不记录为已送达。"""
    params, pool = material_database
    payload = screenshot_result()
    payload["content"][0]["text"] = "No windows found\nNo active window found"
    original = base64.b64decode(payload["content"][1]["data"])
    client = SimpleNamespace(complete=AsyncMock())
    connector = McpConnector(McpCredentials(), reuse_connections=True)
    ids = []

    async with peer(tool_name="Screenshot", tool_result=payload) as (url, state):
        request, scope, snapshot, authority, bridge = execution(url)
        runtime = ToolRuntime(connector, chat_bridge=bridge, material_store=materials)

        class ScreenshotProvider:
            """只替代模型端口，截图和素材读取均通过真实执行图及权限校验。"""

            def validate_options(self, options):
                """测试模型不需要额外供应商参数。"""

            async def stream_turn(self, call):
                """根据本轮真实工具回执决定下一步，不读本地文件或伪造素材 ID。"""
                results = [m.tool_result for m in call.messages if m.tool_result]
                if not results:
                    guidance = "先截图，再对本轮返回的真实图片ID调用 material_get"
                    assert guidance in call.messages[0].text
                    calls = (ToolCall(call_id="shot", name="Screenshot", arguments={}),)
                elif len(results) == 1:
                    result = results[0]
                    ids.append(image_id(result))
                    assert "No windows found" in result.content
                    assert "不代表截图空白" in result.content
                    # 工具图不触发视觉选路；文本模型仍可从真实素材回执完成发送。
                    assert not result.images and not result.image_outputs
                    assert "image_outputs" not in result.model_dump()
                    assert "base64" not in result.model_dump_json()
                    assert not current_tool_images()
                    calls = (ToolCall(call_id="get", name="material_get",
                                      arguments={"id": ids[0]}),) if send_requested else ()
                else:
                    assert call.final_only and results[-1].name == "material_get"
                    assert len(current_tool_images()) == 1
                    calls = ()
                text = "" if calls else (
                    "截图已加入发送队列。" if send_requested else "已取得截图用于观察。"
                )
                if text:
                    yield ModelEvent(kind="text_delta", delta=text)
                yield ModelEvent(kind="turn_end", turn=ModelTurn(
                    model=call.resolved.model.upstream_model, content=text, calls=calls,
                ))

        async def model(**kwargs):
            """接入真实 Agent 图与模型路由，生成和后续投递使用同一图片收集上下文。"""
            assert kwargs["model"] == "chat"
            provider = ScreenshotProvider()
            call = model_call("openai-chat").model_copy(update={
                "messages": (TurnMessage(role="user", text=request.prompt),),
            })
            snapshot.skills, snapshot.resolved, snapshot.fallback = (), call.resolved, None
            router = AgentModelRouter(
                snapshot, {"openai-chat": provider}, CredentialResolver(), call.options,
                has_images=False, timeout_seconds=30,
            )
            prepared = PreparedRun(
                execution_id=scope.execution_id, request=request, snapshot=snapshot,
                authority=authority, call=call, max_steps=2, media_scope=scope, model_router=router,
            )
            async with runtime.open(snapshot, request, authority, media_scope=scope) as tools:
                events = [event async for event in AgentEngine(provider).run(prepared, tools)]
                assert events[-1].kind == "done"
                steps = [event for event in events if event.kind == "tool_result"]
                assert [event.tool for event in steps] == (
                    ["Screenshot", "material_get"] if send_requested else ["Screenshot"]
                )
                serialized = json.dumps([event.model_dump(mode="json") for event in steps])
                assert "image_outputs" not in serialized
                assert payload["content"][1]["data"] not in serialized
                async with materials.open_content(ids[0], owner=scope.owner) as content:
                    assert content.read() == original
            return "".join(event.delta or "" for event in events if event.kind == "text_delta")

        client.complete.side_effect = model
        memory = MySqlConversationMemoryStore(
            params, connect=pool.connect, policy=ConversationMemoryPolicy(
                history_turns=10, max_history_chars=10000, ttl_seconds=3600,
                memory_enabled=False, max_memory_chars=4000,
            ),
        )
        sent = SentMessageStore(params, connect=pool.connect)
        service = ChatService(
            client=client, store=memory, sent_messages=sent, system_prompt="当前角色",
            max_input_chars=1000, cooldown_seconds=0, max_concurrent_requests=2,
            model_router=ContentModelRouter("chat", "vision", "image", "audio"),
        )

        async def event_scope(request_id):
            """出站记录使用真实测试会话与当前代际，不由模型指定。"""
            return DeliveryScope("s", await service.history_generation("s"), request_id)

        recorder = OutgoingRecorder(
            service_provider=lambda: service, store_provider=lambda: sent,
            materials_provider=lambda: materials, scope_provider=event_scope,
        )
        config = RuntimeConfig(onebot_v11_access_token="x" * 40, chat_session_secret="y" * 40)
        gateway = OneBotReplyGateway(lambda: config, recorder=recorder)
        send = AsyncMock(side_effect=ConnectionError("platform offline") if platform_fails
                         else [{"message_id": 1}, {"message_id": 2}])
        bot = SimpleNamespace(**{"send_" + scene + "_msg": send})
        processor = make_pipeline_processor(service, config, recorder, gateway, bot)
        job = ConversationJob(
            job_id="screenshot", request_id="request", created_at=time.time(), session_id="s",
            bot_id="90001", scene=scene, group_id="67890" if scene == "group" else None,
            user_id="12345", prompt=request.prompt,
        )
        try:
            generated = await processor.generate(job)
            # 模拟持久队列重载，发送不再依赖 MCP 连接、模型私有输入或原始桌面文件。
            result = ConversationResult.model_validate_json(
                generated.model_dump_json(by_alias=True),
            )
            assert len(result.tool_images) == int(send_requested)
            if platform_fails:
                with pytest.raises(ConnectionError, match="platform offline"):
                    await processor.deliver_part(job, result, 0)
                asset = await materials.describe(ids[0], owner=scope.owner)
                assert "sent" not in asset.categories
            else:
                for index in range(await processor.delivery_count(job, result)):
                    await processor.deliver_part(job, result, index)
                await processor.commit(job, result)
                first = send.await_args_list[0].kwargs["message"]
                assert (first[0].type == "image") is send_requested
                if send_requested:
                    encoded = first[0].data["file"].split("base64://", 1)[1]
                    assert base64.b64decode(encoded) == original
                    asset = await materials.describe(ids[0], owner=scope.owner)
                    assert "sent" in asset.categories
                    context = await service.conversation_context("s")
                    text = "\n".join(message.content for message in context.messages)
                    assert ids[0] in text and "base64" not in text
                assert send.await_count == 1 + int(send_requested)
            assert len(state["tool_requests"]) == 1
        finally:
            await connector.aclose()
            await service.aclose()


@pytest.mark.parametrize("entry,configured,authorized", [
    ("admin", True, True), ("qq", False, True), ("qq", True, False),
])
async def test_mcp_images_without_qq_material_permission_remain_observations(
    materials, entry, configured, authorized,
):
    """新增登记不能跨入口保存、复活停用的素材工具或自动发送观察图片。"""
    async with peer(tool_name="Screenshot", tool_result=screenshot_result()) as (url, _):
        request, scope, snapshot, authority, bridge = execution(
            url, entry=entry, configured=configured, authorized=authorized,
        )
        connector = McpConnector(McpCredentials())
        runtime = ToolRuntime(connector, chat_bridge=bridge, material_store=materials)
        with capture_tool_images() as captured:
            async with runtime.open(snapshot, request, authority, media_scope=scope) as tools:
                result = await tools.call(ToolCall(call_id="shot", name="Screenshot", arguments={}))
                assert result.images and result.image_outputs
                assert "[本轮工具图片素材]" not in result.content
            assert not captured.items
        assert not (await materials.search(scope.owner, MaterialSearchArguments())).records


@pytest.mark.parametrize("token,context_session,expired,code", [
    (False, None, False, "AGENT_TOOL_UNAUTHORIZED"),
    (True, "other-session", False, "AGENT_TOOL_UNAUTHORIZED"),
    (True, None, True, "DEADLINE_EXCEEDED"),
])
async def test_screenshot_registration_requires_live_matching_qq_context(
    materials, token, context_session, expired, code,
):
    """原图登记前复核当前真实令牌，过期和跨会话请求不得产生素材或投递结果。"""
    async with peer(tool_name="Screenshot", tool_result=screenshot_result()) as (url, _):
        request, scope, snapshot, authority, bridge = execution(
            url, token=token, context_session=context_session, expired=expired,
        )
        runtime = ToolRuntime(McpConnector(McpCredentials()), chat_bridge=bridge,
                              material_store=materials)
        with capture_tool_images() as captured:
            async with runtime.open(snapshot, request, authority, media_scope=scope) as tools:
                with pytest.raises((AgentError, ChatToolError)) as failure:
                    await tools.call(ToolCall(call_id="shot", name="Screenshot", arguments={}))
                assert failure.value.code == code
            assert not captured.items
        assert not (await materials.search(scope.owner, MaterialSearchArguments())).records


async def test_reused_mcp_connection_keeps_each_screenshot_in_its_request_session(materials):
    """复用相同连接和相同图片时，真实素材 ID 仍按会话隔离，不继承前一请求投递上下文。"""
    connector = McpConnector(McpCredentials(), reuse_connections=True)
    ids = []
    async with peer(tool_name="Screenshot", tool_result=screenshot_result(), session_id=True) as (
        url, state,
    ):
        try:
            for session_id in ("first", "second"):
                request, scope, snapshot, authority, bridge = execution(url, session_id=session_id)
                runtime = ToolRuntime(connector, chat_bridge=bridge, material_store=materials)
                with capture_tool_images() as captured:
                    async with runtime.open(
                        snapshot, request, authority, media_scope=scope,
                    ) as tools:
                        result = await tools.call(ToolCall(
                            call_id="same-call", name="Screenshot", arguments={},
                        ))
                        ids.append(image_id(result))
                        if session_id == "second":
                            with pytest.raises(MediaError, match="MATERIAL_NOT_FOUND"):
                                await tools.call(ToolCall(call_id="foreign", name="material_get",
                                                         arguments={"id": ids[0]}))
                            assert not captured.items
                        await tools.call(ToolCall(call_id="own", name="material_get",
                                                 arguments={"id": ids[-1]}))
                        assert len(captured.items) == 1
            assert ids[0] != ids[1]
            assert state["calls"].count("initialize") == 1
        finally:
            await connector.aclose()
