from __future__ import annotations

import pytest
from nonebot.adapters.onebot.v11 import Message, PrivateMessageEvent
from nonebot.adapters.onebot.v11.event import Sender

from agent_bot.integrations.onebot.tooling import ChatToolSessionManager


def _private_event() -> PrivateMessageEvent:
    """创建不依赖外部 OneBot 的私聊事件。"""

    return PrivateMessageEvent(
        time=1_700_000_000,
        self_id=90001,
        post_type="message",
        sub_type="friend",
        user_id=10001,
        message_type="private",
        message_id=1,
        message=Message("生成语音"),
        original_message=Message("生成语音"),
        raw_message="生成语音",
        font=0,
        sender=Sender(user_id=10001, nickname="测试用户"),
        to_me=True,
    )


@pytest.mark.parametrize("is_owner,mcp_enabled,has_store,expected", [
    (True, True, True, {"ls", "bash"}),
    (False, True, True, set()),
    (True, False, True, set()),
    (True, True, False, set()),
])
def test_host_tools_require_owner_and_existing_session_gates(
    chat_plugin, is_owner, mcp_enabled, has_store, expected,
):
    """主人本机能力保留 MCP 和会话存储门禁，自动群聊没有真人身份。"""
    config = chat_plugin.plugin_config.model_copy(update={
        "chat_mcp_enabled": mcp_enabled, "superusers": {"10001"} if is_owner else set(),
    })
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: object() if has_store else None,
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group: None,
    )
    assert set(manager.available_tools(_private_event())) & {"ls", "bash"} == expected
    assert not set(manager.available_group_tools()) & {"ls", "bash"}


async def test_queued_host_tools_reject_automatic_or_revoked_owner(chat_plugin, monkeypatch):
    """队列只恢复真人主人的显式工具，自动来源和已撤销主人均失败。"""
    from unittest.mock import Mock

    from agent_bot.services.conversation_queue import ConversationJob
    from agent_bot.services.tool_sessions import ToolSessionStore

    config = chat_plugin.plugin_config.model_copy(update={
        "chat_mcp_enabled": True, "superusers": {"10001"},
    })
    sessions = ToolSessionStore(ttl_seconds=30, max_sessions=2)
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: sessions,
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group: None,
    )
    monkeypatch.setattr(manager, "queued_bot", lambda _: Mock(self_id="90001"))
    job = ConversationJob(
        job_id="host-tools", request_id="qq-host-tools", created_at=1700000000,
        session_id="destination", bot_id="90001", scene="private", user_id="10001",
        prompt="列出目录", memory_source_text="列出目录", chat_tools=("ls", "bash"),
    )
    async with manager.open_queued_session(job) as lease:
        assert set(lease.tools) == {"ls", "bash"}
        assert (await sessions.resolve(lease.token)).allowed_tools == frozenset({"ls", "bash"})
    automatic = job.model_copy(update={"request_id": "auto-host-tools"})
    with pytest.raises(RuntimeError, match="configuration changed"):
        async with manager.open_queued_session(automatic):
            pytest.fail("自动任务不能借用主人身份")
    config = config.model_copy(update={"superusers": set()})
    with pytest.raises(RuntimeError, match="configuration changed"):
        async with manager.open_queued_session(job):
            pytest.fail("已撤销主人不能恢复旧工具授权")


@pytest.mark.parametrize("is_owner", [True, False])
async def test_material_library_access_requires_human_owner_in_direct_and_queue(
    chat_plugin, monkeypatch, is_owner,
):
    """主人无其他聊天工具也能获签素材权限，自动回复不继承真人身份。"""
    from unittest.mock import Mock

    from agent_bot.services.conversation_queue import ConversationJob
    from agent_bot.services.tool_sessions import ToolSessionStore

    config = chat_plugin.plugin_config.model_copy(update={
        "chat_mcp_enabled": True, "superusers": {"10001"} if is_owner else set(),
        "chat_job_enabled": False, "chat_tagged_memory_enabled": False,
        "chat_image_generation_enabled": False, "chat_mention_tool_enabled": False,
    })
    sessions = ToolSessionStore(ttl_seconds=30, max_sessions=2)
    bot = Mock(self_id="90001")
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: sessions,
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group: None,
    )
    async with manager.open_chat_session(bot, _private_event(), "destination") as lease:
        from agent_bot.state import current_conversation_source

        # 即使记忆和其他工具关闭，真实入站仍保留独立来源，供长期演化使用。
        binding = current_conversation_source.get()
        assert binding.session_id == 'destination'
        assert binding.source['source_event_id'] == 'qq:90001:1'
        assert binding.source['source_text'] == '生成语音'
        if is_owner:
            assert (await sessions.resolve(lease.token)).material_library_access is True
        else:
            assert lease.token is None
    assert current_conversation_source.get() is None
    monkeypatch.setattr(manager, "queued_bot", lambda _: bot)
    job = ConversationJob(job_id="material-access", request_id="qq-material-access", created_at=1,
                          session_id="destination", bot_id="90001", scene="private",
                          user_id="10001", prompt="发送素材", memory_source_text="发送素材")
    async with manager.open_queued_session(job) as lease:
        if is_owner:
            assert (await sessions.resolve(lease.token)).material_library_access is True
        else:
            assert lease.token is None
    automatic = job.model_copy(update={"request_id": "auto-material-access"})
    async with manager.open_queued_session(automatic) as lease:
        assert lease.token is None
    # 即使自动任务借用主人的 user_id 并持有正常工具令牌，也不能获得跨群权限。
    monkeypatch.setattr(manager, "_image_tasks_provider", lambda: object())
    automatic = automatic.model_copy(update={"chat_tools": ("local_workflow_cancel",)})
    async with manager.open_queued_session(automatic) as lease:
        assert (await sessions.resolve(lease.token)).material_library_access is False


@pytest.mark.parametrize("enabled,mcp,configured", [
    (True, True, True), (False, True, True), (True, False, True), (True, True, False),
])
def test_available_tools_includes_tts_only_when_database_client_exists(
    chat_plugin, enabled: bool, mcp: bool, configured: bool,
) -> None:
    """数据库未完成配置时暴露工具，或配置完成后遗漏工具，均应失败。"""

    config = chat_plugin.plugin_config.model_copy(
        update={"chat_mcp_enabled": mcp, "chat_tts_enabled": enabled}
    )
    client = object() if configured else None
    manager = ChatToolSessionManager(
        config_provider=lambda: config,
        store_provider=lambda: object(),
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group_id: None,
        tts_service_provider=lambda: client,
    )

    expected = ("tts_generate",) if enabled and mcp and configured else ()
    assert manager.available_tools(_private_event()) == expected


def test_workflow_tools_follow_comfy_plugin_capability(chat_plugin) -> None:
    """Comfy 停用时工作流工具不可见，启用后才恢复完整工具集。"""

    config = chat_plugin.plugin_config.model_copy(update={
        "chat_mcp_enabled": True,
        "chat_image_generation_enabled": True,
        "chat_local_workflow_enabled": True,
    })
    common = dict(
        config_provider=lambda: config,
        store_provider=lambda: object(),
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group_id: None,
        workflow_service_provider=lambda: object(),
        image_tasks_provider=lambda: object(),
    )
    disabled = ChatToolSessionManager(
        **common, workflow_plugin_enabled_provider=lambda: False,
    )
    assert set(disabled.available_tools(_private_event())) == {"image_generate"}

    enabled = ChatToolSessionManager(
        **common, workflow_plugin_enabled_provider=lambda: True,
    )
    assert set(enabled.available_tools(_private_event())) == {
        "image_generate",
        "local_workflow_list",
        "local_workflow_generate_image",
        "local_workflow_generate_video",
        "local_workflow_tasks",
        "local_workflow_cancel",
    }


def test_available_group_tools_excludes_user_only_jobs(chat_plugin) -> None:
    """自动发言保留普通群聊能力，但不获得要求真人委托的定时任务工具。"""

    config = chat_plugin.plugin_config.model_copy(
        update={
            "chat_mcp_enabled": True,
            "chat_job_enabled": True,
            "chat_tagged_memory_enabled": True,
            "chat_mention_tool_enabled": True,
            "chat_local_workflow_enabled": True,
            "chat_tts_enabled": True,
        }
    )
    manager = ChatToolSessionManager(
        config_provider=lambda: config,
        store_provider=lambda: object(),
        naraka_service_provider=lambda: object(),
        group_member_refresher=lambda _bot, _group_id: None,
        workflow_service_provider=lambda: object(),
        tts_service_provider=lambda: object(),
        memory_store_provider=lambda: object(),
    )

    assert manager.available_group_tools() == (
        "memory",
        "naraka_query",
        "naraka_search",
        "mention_member",
        "local_workflow_list",
        "local_workflow_generate_image",
        "local_workflow_generate_video",
        "tts_generate",
    )


@pytest.mark.parametrize("automatic", [True, False])
async def test_job_identity_does_not_break_auto_speak_tool_binding(
    chat_plugin, monkeypatch, automatic,
):
    """真实工具桥接与 Job 绑定验证来源身份；自动发言保留群成员工具，真人保留 Job。"""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock

    from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
    from agent_bot.agent.tools.chat import ChatToolBridge
    from agent_bot.agent.tools.runtime import ToolRuntime
    from agent_bot.integrations.mcp import ChatMcpServer
    from agent_bot.jobs.tools import JobTools
    from agent_bot.models import ChatContext
    from agent_bot.services.chat_tools import build_chat_tool_registry
    from agent_bot.services.conversation_queue import ConversationJob
    from agent_bot.services.tool_sessions import ToolSessionStore

    class EmptyConnector:
        """只替换远程连接，不运行模型或向 QQ 发消息。"""

        @asynccontextmanager
        async def open(self, *args, **kwargs):
            """本轮没有远程工具，保留实际本地工具装配。"""
            yield SimpleNamespace(tools=(), warnings=())

    config = chat_plugin.plugin_config.model_copy(update={
        "chat_mcp_enabled": True, "chat_job_enabled": True,
        "chat_mention_tool_enabled": True, "chat_tagged_memory_enabled": False,
    })
    sessions = ToolSessionStore(ttl_seconds=30, max_sessions=2)
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: sessions,
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group: None,
    )
    monkeypatch.setattr(manager, "queued_bot", lambda _: Mock(self_id="90001"))
    tools = (manager.available_group_tools() if automatic
             else manager.available_tools(_private_event()))
    job = ConversationJob(
        job_id="identity-regression",
        request_id="auto-regression" if automatic else "qq-regression",
        created_at=1, session_id="group-session", bot_id="90001", group_id="20001", scene="group",
        user_id="90001" if automatic else "10001", prompt="傻桃",
        memory_source_text=None if automatic else "稍后提醒我",
        auto_speak_max_reply_chars=100 if automatic else None, chat_tools=tools,
        chat_context=ChatContext(scene="group", botId="90001", groupId="20001", senderId="10001"),
    )
    server = ChatMcpServer(store=sessions, registry=build_chat_tool_registry(),
                          allowed_hosts=["localhost:*"])
    runtime = ToolRuntime(EmptyConnector(), ChatToolBridge(server), job_tools=JobTools(Mock()))
    snapshot = SimpleNamespace(agent=None, mcps=(), resolved=SimpleNamespace(
        model=SimpleNamespace(reference="model:1"),
    ))
    async with manager.open_queued_session(job) as lease:
        context = await sessions.resolve(lease.token)
        assert context.user_id == job.user_id
        assert context.chat_context.sender_id == "10001"
        async with runtime.open(
            snapshot,
            AgentRequest(model="model:1", session_id=job.session_id,
                         request_id=job.request_id, prompt=job.prompt),
            ExecutionAuthority(entry="qq", allowed_tools=lease.tools, chat_token=lease.token),
        ) as bound:
            assert {tool.name for tool in bound.definitions} == (
                {"mention_member"} if automatic else {"job"}
            )


@pytest.mark.asyncio
async def test_memory_identity_is_bound_in_direct_and_queued_sessions(chat_plugin, monkeypatch):
    """同步和队列入口只使用真实事件身份，关闭热配置后移除工具。"""
    from unittest.mock import Mock

    from agent_bot.services.conversation_queue import ConversationJob
    from agent_bot.services.tool_sessions import ToolSessionStore

    config = chat_plugin.plugin_config.model_copy(update={"chat_mcp_enabled": True})
    sessions = ToolSessionStore(ttl_seconds=30, max_sessions=3)
    memory_store = Mock()
    bot = Mock(self_id="90001")
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: sessions,
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group_id: None,
        memory_store_provider=lambda: memory_store,
    )
    assert manager.available_tools(_private_event()) == ("memory",)
    async with manager.open_chat_session(bot, _private_event(), "bound-session") as lease:
        context = await sessions.resolve(lease.token)
        assert context.memory_session.identity.bot_id == "90001"
        assert context.memory_session.identity.session_id == "bound-session"
        assert context.memory_session.identity.user_id == "10001"
        assert context.memory_session.identity.group_id is None
        assert context.memory_session.identity.source_text == "生成语音"
        assert context.memory_session.identity.source_event_id == "qq:90001:1"
        assert context.memory_session.identity.source_time.timestamp() == 1_700_000_000
    monkeypatch.setattr(manager, "queued_bot", lambda _bot_id: bot)
    job = ConversationJob(
        job_id="memory-test", request_id="memory-test", created_at=1,
        session_id="group-session", bot_id="90001", scene="group", group_id="20000",
        user_id="10002", prompt="你好", chat_tools=("memory",),
    )
    async with manager.open_queued_session(job) as lease:
        context = await sessions.resolve(lease.token)
        assert context.memory_session.identity.session_id == "group-session"
        assert context.memory_session.identity.user_id == "10002"
        assert context.memory_session.identity.group_id == "20000"
        assert context.memory_session.identity.source_text is None
    human_job = job.model_copy(update={"request_id": "qq-memory-test", "created_at": 1700000000,
                                       "recent_group_context": "群友说喜欢辣椒",
                                       "memory_source_text": "你好"})
    async with manager.open_queued_session(human_job) as lease:
        context = await sessions.resolve(lease.token)
        assert context.memory_session.identity.source_text == "你好"
        assert context.memory_session.identity.source_event_id == "queue:90001:memory-test"
        assert context.memory_session.identity.source_time.timestamp() == 1700000000
    legacy_job = human_job.model_copy(update={"memory_source_text": None})
    async with manager.open_queued_session(legacy_job) as lease:
        context = await sessions.resolve(lease.token)
        assert context.memory_session.identity.source_text is None
        assert context.memory_session.identity.source_event_id is None
    config = config.model_copy(update={"chat_tagged_memory_enabled": False})
    assert manager.available_tools(_private_event()) == ()
    with pytest.raises(RuntimeError, match="configuration changed"):
        async with manager.open_queued_session(job):
            pytest.fail("a disabled tool must not open")


async def test_memory_embedding_service_uses_explicit_runtime_catalog(chat_plugin):
    """稳定模型引用与目录一起装配语义检索，留空模型保留标签检索。"""
    from unittest.mock import Mock

    from agent_bot.memory.retrieval import HybridMemorySearch
    from agent_bot.services.tool_sessions import ToolSessionStore

    config = chat_plugin.plugin_config.model_copy(update={
        "chat_mcp_enabled": True, "chat_memory_embedding_model": "model:31",
    })
    sessions = ToolSessionStore(ttl_seconds=30, max_sessions=3)
    catalog = object()
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: sessions,
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group: None,
        memory_store_provider=lambda: Mock(), catalog_provider=lambda: catalog,
    )
    async with manager.open_chat_session(Mock(self_id="90001"), _private_event(), "test") as lease:
        context = await sessions.resolve(lease.token)
        search = context.memory_session.semantic_search
        assert isinstance(search, HybridMemorySearch)
        assert search._embedder._catalog is catalog
        assert search._embedder._model_reference == "model:31"
    config = config.model_copy(update={"chat_memory_embedding_model": ""})
    async with manager.open_chat_session(Mock(self_id="90001"), _private_event(), "test") as lease:
        assert (await sessions.resolve(lease.token)).memory_session.semantic_search is None


@pytest.mark.parametrize("configured,mcp", [(True, True), (False, True), (True, False)])
def test_image_management_remains_available_when_generation_is_disabled(
    chat_plugin, configured: bool, mcp: bool,
) -> None:
    """关闭生图后仍能管理已提交任务；没有服务或 MCP 权限时隐藏工具。"""

    config = chat_plugin.plugin_config.model_copy(update={
        "chat_mcp_enabled": mcp,
        "chat_local_workflow_enabled": False,
    })
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: object(),
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group_id: None,
        image_tasks_provider=lambda: object() if configured else None,
    )
    expected = ("local_workflow_tasks", "local_workflow_cancel") if configured and mcp else ()
    assert manager.available_tools(_private_event()) == expected


async def test_image_management_binds_service_and_owner_for_direct_and_queued_sessions(
    chat_plugin, monkeypatch,
) -> None:
    """两种聊天入口的任务管理只能使用真实消息身份。"""

    from unittest.mock import Mock

    from agent_bot.services.conversation_queue import ConversationJob
    from agent_bot.services.tool_sessions import ToolSessionStore

    config = chat_plugin.plugin_config.model_copy(update={"chat_mcp_enabled": True})
    sessions = ToolSessionStore(ttl_seconds=30, max_sessions=3)
    service = object()
    bot = Mock(self_id="90001")
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: sessions,
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group_id: None,
        image_tasks_provider=lambda: service,
    )
    async with manager.open_chat_session(bot, _private_event(), "bound-session") as lease:
        context = await sessions.resolve(lease.token)
        assert context.image_tasks is service
        assert (context.bot_user_id, context.session_id, context.user_id) == (
            "90001", "bound-session", "10001",
        )
    monkeypatch.setattr(manager, "queued_bot", lambda _bot_id: bot)
    job = ConversationJob(
        job_id="management-test", request_id="management-test", created_at=1,
        session_id="group-session", bot_id="90001", scene="group", group_id="20000",
        user_id="10002", prompt="取消任务", chat_tools=("local_workflow_cancel",),
    )
    async with manager.open_queued_session(job) as lease:
        context = await sessions.resolve(lease.token)
        assert context.image_tasks is service
        assert (context.bot_user_id, context.session_id, context.user_id) == (
            "90001", "group-session", "10002",
        )
