"""定时 Agent 复用 QQ 工具授权、图片队列及媒体投递的离线联调。"""

import base64
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import fakeredis.aioredis
import pytest
from tests.agent.conftest import agent_database, agent_params, seeded_model  # noqa: F401
from tests.jobs.test_delivery import lease
from tests.jobs.test_executor import EmptyConnector, MemorySettings
from tests.jobs.test_store import create, scope

from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.contracts import AgentCreate, ModelEvent, ModelTurn, ToolCall
from agent_bot.agent.records import AgentRunStore
from agent_bot.agent.service import AgentService
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.ai.errors import AiError
from agent_bot.integrations.onebot.queue_processor import ConversationQueueProcessor
from agent_bot.integrations.onebot.tooling import ChatToolSessionManager
from agent_bot.integrations.sqlite_queue import SqliteConversationQueueStore
from agent_bot.integrations.sqlite_tool_operations import SqliteToolOperationStore
from agent_bot.integrations.tool_operations import RedisToolOperationStore
from agent_bot.jobs.executor import JobAgentExecutor
from agent_bot.jobs.tools import JobTools
from agent_bot.media_artifacts import ImageArtifact
from agent_bot.services.chat_tools import ChatToolContext, SpeechCollector
from agent_bot.services.conversation_queue import ConversationJob, PersistedGeneratedReply
from agent_bot.services.replies import GeneratedReply
from agent_bot.services.tool_images import capture_tool_images, record_tool_images
from agent_bot.services.tool_operations import JobResultEffect, ReplyEffect
from agent_bot.services.tool_sessions import ToolSessionStore
from agent_bot.services.workflow_execution import (
    GeneratedWorkflowImage,
    WorkflowImageRequest,
    WorkflowSummary,
)
from agent_bot.settings import VersionedSettings

# ruff: noqa: F811 -- pytest 按参数名注入导入的独立数据库夹具。

QUEUE_SCHEMA = Path(__file__).resolve().parents[2] / "sql/agent_bot_queue_init.sqlite.sql"


@pytest.fixture(params=["sqlite", "redis"])
async def operations(request, tmp_path, monkeypatch):
    """两个持久后端均使用独立临时库或 FakeRedis，不接触本机实例。"""
    if request.param == "redis":
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        try:
            yield RedisToolOperationStore(redis, key_prefix="scheduled", ttl_seconds=60)
        finally:
            await redis.aclose()
    else:
        from agent_bot.integrations import sqlite_queue_database

        monkeypatch.setattr(
            sqlite_queue_database, "queue_schema_sql", lambda: QUEUE_SCHEMA.read_text("utf-8"),
        )
        path = str(tmp_path / "queue.sqlite3")
        queue = SqliteConversationQueueStore(
            path, key_prefix="scheduled", max_pending=10, result_ttl_seconds=60,
        )
        await queue.initialize()
        yield SqliteToolOperationStore(path, key_prefix="scheduled", ttl_seconds=60)


def processor(config, operations, *, workflow=None):
    """使用真实编排器及持久回执，替换模型、QQ 和队列入队的网络边界。"""
    service = SimpleNamespace(client=SimpleNamespace(acknowledge_job=AsyncMock()))
    return ConversationQueueProcessor(
        config_provider=lambda: config, chat_service_provider=lambda: service,
        runtime_lease=lease, tool_session_provider=Mock(), bot_provider=lambda _: Mock(),
        reply_composer=SimpleNamespace(compose=AsyncMock(return_value=GeneratedReply(
            text="自拍发过去啦~", requestId="completed",
        ))), reply_gateway=SimpleNamespace(
            send_bot_exact_part=AsyncMock(), send_media_bot=AsyncMock(),
        ), operation_store_provider=lambda: operations, image_submitter=AsyncMock(),
        workflow_service_provider=lambda: workflow,
    )


def delivery_job(job, content):
    """模拟轮询器只交接已完成任务，保持原群和持久提醒目标。"""
    identity = f"ai-job-{job.id}"
    return ConversationJob(
        jobId=identity, requestId=identity, createdAt=1, sessionId=job.session_id,
        botId=job.bot_id, scene=job.scene, groupId=job.group_id, userId=job.sender_id,
        prompt=job.prompt, aiJobId=job.id,
        aiJobReply=PersistedGeneratedReply(text=content, requestId=identity),
        mentionTargetId=job.mention_target_id,
    )


async def test_selfie_job_uses_agent_workflow_rules_and_recovers_without_resubmitting(
    agent_database, agent_params, seeded_model, job_store, job_clock, operations, monkeypatch,
):
    """先查列表再提交桃桃专属参考；重入不重复开画，完成后原群原生 @ 创建者。"""
    tools = ("job", "image_generate", "local_workflow_list", "local_workflow_generate_image")
    catalog = AgentCatalog(agent_params, connect=agent_database.connect)
    await catalog.create_agent(AgentCreate(
        code="taotao-v1", name="桃桃", model_id=seeded_model[2].id,
        system_prompt="使用桃桃的语气", tools=tools, enabled=True,
    ))
    summary = WorkflowSummary(
        "taotao-qwen-multi-reference", "桃桃多图细节参考生图", "桃桃自拍专用参考",
        workflow_type="fixed_reference",
    )
    workflow = SimpleNamespace(
        list_workflows=AsyncMock(return_value=(summary,)),
        describe_workflow=AsyncMock(return_value=summary),
        prepare_request=AsyncMock(return_value=WorkflowImageRequest(
            workflow_key=summary.key, positive_prompt="粉白长发、狐耳、桃花发饰，手机自拍近景",
            fixed_reference=True, workflow_sha256="a" * 64,
        )), generate=AsyncMock(return_value=GeneratedWorkflowImage(
            "image/png", b"\x89PNG\r\n\x1a\nselfie",
        )),
    )

    class Provider:
        """模型仅按实际工具定义调用，不触发任何真实付费接口。"""

        def __init__(self):
            """记录真实 Agent 工具循环的每一轮。"""
            self.calls = []

        def validate_options(self, options):
            """接受由生产模型目录解析出的选项。"""

        async def stream_turn(self, call):
            """成功排队后直接结束模型循环，完成文案由图片投递后的独立流程生成。"""
            self.calls.append(call)
            if len(self.calls) == 1:
                tool = ToolCall(call_id="list", name="local_workflow_list", arguments={})
            elif len(self.calls) == 2:
                receipt = next(m.tool_result for m in call.messages if m.tool_result)
                assert summary.key in receipt.content
                tool = ToolCall(call_id="draw", name="local_workflow_generate_image", arguments={
                    "workflow_key": summary.key,
                    "positive_prompt": "粉白长发、狐耳、桃花发饰，手机自拍近景",
                    "start_reply": "来啦哥哥，自拍给你~",
                })
            else:
                raise AssertionError("排队成功后不得再次调用主请求模型")
            yield ModelEvent(kind="turn_end", turn=ModelTurn(model="fake", calls=(tool,)))

    settings = MemorySettings()
    settings.stored = VersionedSettings(settings.load().config.model_copy(update={
        "chat_image_generation_enabled": True, "chat_local_workflow_enabled": True,
    }), 1)
    config = settings.load().config
    channel = processor(config, operations, workflow=workflow)
    manager = ChatToolSessionManager(
        config_provider=lambda: config,
        store_provider=lambda: ToolSessionStore(ttl_seconds=120, max_sessions=1),
        naraka_service_provider=lambda: None, group_member_refresher=AsyncMock(),
        workflow_service_provider=lambda: workflow, image_tasks_provider=lambda: Mock(),
        operation_store_provider=lambda: operations,
    )
    monkeypatch.setattr(manager, "queued_bot", lambda _: Mock())
    contexts = []

    async def context_factory(job, allowed):
        """复用真实 QQ 会话装配，仅替换平台连接与模型。"""
        context = await manager.scheduled_context(job, allowed)
        context.workflow_collector.submit = lambda value, text: channel.submit_scheduled_image(
            job, value, text,
        )
        contexts.append(context)
        return context

    provider = Provider()
    agent = AgentService(
        catalog, AgentRunStore(agent_params, connect=agent_database.connect), CredentialResolver(),
        {"openai-chat": provider}, ToolRuntime(EmptyConnector(), job_tools=JobTools(job_store)),
    )
    executor = JobAgentExecutor(agent, job_store, settings)
    executor.bind_context_factory(context_factory, channel.save_scheduled_result)
    job = await job_store.create(scope(
        agent_code="taotao-v1", model=seeded_model[2].reference,
        execution_context={"tools": tools, "delivery": {"mention_target_id": "10002"}},
    ), create(prompt="先查询工作流，再使用桃桃专属多图参考生成自拍"))
    job_clock[0] += timedelta(seconds=2)
    claimed = await job_store.claim_due()
    completion = await executor(claimed)
    assert {tool.name for tool in provider.calls[0].tools} == set(tools)
    assert len(provider.calls) == 2 and completion.content == "绘图任务已提交"
    queued = channel._image_submitter.await_args.args[0]
    assert queued.workflow_request.workflow_key == summary.key
    assert queued.workflow_request.fixed_reference and queued.media_output is None
    assert queued.user_id == job.sender_id and queued.group_id == job.group_id
    assert queued.request_id.startswith(f"ai-job-{job.id}")
    assert contexts[0].memory_session is None and not contexts[0].material_library_access
    channel._reply_gateway.send_bot_exact_part.assert_awaited_once()
    start = channel._reply_gateway.send_bot_exact_part.await_args.kwargs["reply"]
    assert start.text == "来啦哥哥，自拍给你~"
    # 模拟 Agent 已结束而主库还未确认：同一租约再次执行直接恢复完整结果。
    assert (await executor(claimed)).content == completion.content
    assert len(provider.calls) == 2
    channel._image_submitter.assert_awaited_once()
    assert await job_store.finish(
        job.id, lease_token=claimed.lease_token, result=completion.content,
    )
    restored = await channel.generate(delivery_job(job, completion.content))
    assert restored.kind == "IMAGE_QUEUED"
    assert await channel.delivery_count(delivery_job(job, completion.content), restored) == 0
    await channel.commit(delivery_job(job, completion.content), restored)
    channel._chat_service_provider().client.acknowledge_job.assert_awaited_once_with(
        "10001", job.id,
    )
    # 真正生成发生在独立图片队列；发送图片后才发送完成文案并 @ 原请求者。
    generated = await channel.generate(queued)
    workflow.generate.assert_awaited_once()
    assert workflow.generate.await_args.kwargs["workflow_sha256"] == "a" * 64
    await channel.deliver_part(queued, generated, 0)
    await channel.deliver_part(queued, generated, 1)
    channel._reply_gateway.send_media_bot.assert_awaited_once()
    notice = channel._reply_gateway.send_bot_exact_part.await_args.kwargs
    assert notice["prefix"].data["qq"] == "10002" and notice["target_id"] == "10003"


@pytest.mark.parametrize("kind", ["speech", "mention", "image", "silent", "multi"])
async def test_job_media_and_mentions_survive_result_handoff(
    job_store, job_clock, operations, kind,
):
    """语音、工具图片、提醒及沉默沿用普通回复协议，跨持久交接不退化成纯正文。"""
    job = await job_store.create(scope(), create())
    job_clock[0] += timedelta(seconds=2)
    claimed = await job_store.claim_due()
    config = MemorySettings().load().config.model_copy(update={
        "chat_multi_reply_enabled": kind == "multi",
    })
    channel = processor(config, operations)
    context = ChatToolContext(
        session_id=job.session_id, user_id=job.sender_id,
        allowed_tools=frozenset({"mention_member"}),
        job_id=f"ai-job-{job.id}", operation_store=operations,
    )
    answer = "完成啦"
    with capture_tool_images():
        if kind == "speech":
            context.tts_collector = SpeechCollector()
            await context.tts_collector.restore("语音正文", b"RIFF0000WAVEaudio")
        elif kind == "mention":
            await context.reply_collector.select(
                ReplyEffect(text="提醒", target_user_id=10004),
                job_id=context.job_id, store=operations,
            )
        elif kind == "image":
            record_tool_images((ImageArtifact(
                mimeType="image/png", data=base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode(),
            ),))
            answer = ""
        elif kind == "silent":
            answer = "[]"
        else:
            answer = '["第一条", "第二条"]'
        content = await channel.save_scheduled_result(claimed, context, answer)
    result = await channel.generate(delivery_job(job, content))
    saved = await operations.completed(context.job_id, "job_result")
    assert isinstance(saved, JobResultEffect)
    if kind == "speech":
        assert result.kind == "MEDIA" and result.media.items[0].type == "AUDIO"
    elif kind == "mention":
        assert result.kind == "TOOL_REPLY" and result.mention_target_id == "10004"
    elif kind == "image":
        assert result.kind == "TOOL_IMAGES" and len(result.tool_images) == 1
    elif kind == "silent":
        assert result.kind == "SILENT"
        await channel.commit(delivery_job(job, content), result)
        channel._chat_service_provider().client.acknowledge_job.assert_awaited_once()
    else:
        assert result.multi_reply and result.delivery_parts == ("第一条", "第二条")


async def test_disabled_workflow_dependency_fails_without_replacing_agent_tools(
    job_store, job_clock,
):
    """当前入口停用工作流时明确失败，不从已保存授权中悄悄删除工具或改用通用模型。"""
    await job_store.create(scope(execution_context={
        "tools": ["local_workflow_list", "local_workflow_generate_image"],
    }), create())
    job_clock[0] += timedelta(seconds=2)
    claimed = await job_store.claim_due()
    manager = ChatToolSessionManager(
        config_provider=lambda: MemorySettings().load().config,
        store_provider=lambda: ToolSessionStore(ttl_seconds=120, max_sessions=1),
        naraka_service_provider=lambda: None,
        group_member_refresher=AsyncMock(),
    )
    with pytest.raises(AiError) as failed:
        await manager.scheduled_context(claimed, frozenset(claimed.execution_context.tools))
    assert failed.value.code == "AGENT_TOOL_UNAVAILABLE"


async def test_disconnected_qq_does_not_prevent_independent_agent_tools(
    job_store, job_clock, monkeypatch,
):
    """QQ 暂时离线不阻止已授权的独立工具先执行，模型调用时仍能获得完整权限快照。"""
    tools = frozenset({"read_url", "knowledge_search", "job"})
    await job_store.create(scope(execution_context={"tools": tuple(tools)}), create())
    job_clock[0] += timedelta(seconds=2)
    claimed = await job_store.claim_due()
    manager = ChatToolSessionManager(
        config_provider=lambda: MemorySettings().load().config,
        store_provider=lambda: ToolSessionStore(ttl_seconds=120, max_sessions=1),
        naraka_service_provider=lambda: None, group_member_refresher=AsyncMock(),
    )

    def disconnected(_bot_id):
        """模拟平台未连接，不访问真实 QQ 适配器。"""
        raise ConnectionError("OneBot is not connected")

    monkeypatch.setattr(manager, "queued_bot", disconnected)
    context = await manager.scheduled_context(claimed, tools)
    assert context.bot is None and context.allowed_tools == tools
