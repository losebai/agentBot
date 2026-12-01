"""验证 QQ 原话经语境模型进入本地缓冲，并和派生请求隔离。"""

import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.ai.call_records import CallRecordStore
from agent_bot.ai.contracts import TextRequest
from agent_bot.ai.errors import AiError
from agent_bot.ai.routing import RoutingAiClient
from agent_bot.config import RuntimeConfig
from agent_bot.database import database_connector
from agent_bot.evolution.rules import TRAITS
from agent_bot.evolution.service import EvolutionService
from agent_bot.integrations import memory_lifecycle
from agent_bot.integrations.onebot.memory_source import queued_evolution_source
from agent_bot.integrations.tagged_memory_store import TaggedMemoryStore
from agent_bot.knowledge.review import KnowledgeReviewStore, review_once
from agent_bot.memory.admission import TopicAdmission
from agent_bot.memory.buffer import MemoryBufferStore
from agent_bot.memory.context import MemoryContext
from agent_bot.models import ChatMessage, LlmRequestOptions
from agent_bot.services.conversation_queue import ConversationJob
from agent_bot.services.tagged_memory import MemoryArguments, MemoryIdentity
from agent_bot.settings import DatabaseParams, SettingsStore
from agent_bot.state import current_conversation_source

ROOT = Path(__file__).resolve().parents[2]
SECRET = "memory-context-test-secret-for-qq"


def qq_job(event: int, *, speaker: str = "20001", group: str = "30001") -> ConversationJob:
    """复用生产队列契约，模型提示包含不属于本人原话的引用。"""
    now = datetime.now(UTC).timestamp() - 1
    return ConversationJob(
        jobId=f"{event:032x}", requestId=f"qq-{event}", createdAt=now, sessionId="shared-group",
        botId="10001", groupId=group, userId=speaker, scene="group",
        prompt="转发的他人原话", memorySourceText=f"真人原话 {event}",
        sourceMessageId=event, sourceMessageTime=now,
    )


@pytest.fixture
def build_memory_runtime(tmp_path):
    """在同一临时 SQLite 库保存运行设置并读取真实缓冲。"""
    path = tmp_path / "context.db"
    with sqlite3.connect(path) as conn:
        conn.executescript((ROOT / "sql/agent_bot_init.sqlite.sql").read_text("utf-8"))
    params = DatabaseParams(backend="sqlite", sqlite_path=str(path))
    store = MemoryBufferStore(
        params, idle_ttl=timedelta(hours=24), max_age=timedelta(hours=72),
    )
    answer = SimpleNamespace(content='{"action":"new","title":"排班"}', admission=None)

    async def classify(request: TextRequest, *, validate_content):
        """模拟真实模型完成后、归档前的协议校验。"""
        response = (answer.admission if request.request_id.startswith("memory-buffer-topic-")
                    else answer.content)
        validate_content(response)

    service = SimpleNamespace(
        complete=AsyncMock(side_effect=classify), maximum_context_chars=120_000,
    )

    def build(promotion: dict[str, object], *, archive: bool = False, knowledge: bool = False):
        """模型使用持久化后重新加载的策略，覆盖配置的序列化与校验。"""
        config = RuntimeConfig(
            onebot_v11_access_token="offline-onebot-token-longer-than-thirty-two-characters",
            chat_session_secret=SECRET,
            chat_auto_decision_enabled=archive,
            chat_auto_decision_memory_buffer_enabled=True,
            chat_auto_decision_model="model:1",
            chat_auto_decision_knowledge_enabled=knowledge,
            chat_memory_buffer_promotion=promotion,
        )
        settings = SettingsStore(params, static_config=config)
        settings.initialize(config)
        context = MemoryContext(
            store, service, model="model:1", timeout_seconds=30, secret=SECRET,
            records=CallRecordStore(params, connect=database_connector(params)),
            promotion_policy=settings.load().config.chat_memory_buffer_promotion,
            admission=TopicAdmission(
                TaggedMemoryStore(params, secret=SECRET),
            ) if archive else None,
            knowledge=KnowledgeReviewStore(params, connect=database_connector(params))
            if knowledge else None,
        )
        return context, service.complete, answer, path

    return build


@pytest.fixture
def memory_runtime(build_memory_runtime):
    """普通语境测试使用策略默认条数。"""
    return build_memory_runtime({"strategy": "message_count"})


async def ingest(context: MemoryContext, job: ConversationJob, *, tenant_id=None) -> None:
    """按真实队列绑定加载事件来源。"""
    binding = queued_evolution_source(job, SECRET)
    assert binding is not None
    await context.ingest(binding, request_id=job.request_id, tenant_id=tenant_id)


async def test_memory_logs_keep_dropped_replayed_and_failed_events(memory_runtime):
    """从统一归档读取真实处理结果，日志不复制原话或贡献模型统计。"""
    context, classify, answer, path = memory_runtime
    await ingest(context, qq_job(101))
    await ingest(context, qq_job(101))
    answer.content = '{"action":"drop"}'
    await ingest(context, qq_job(102))
    classify.side_effect = AiError("AI_TIMEOUT", status_code=504)
    with pytest.raises(AiError, match="AI_TIMEOUT"):
        await ingest(context, qq_job(103))
    with pytest.raises(AiError, match="AI_TIMEOUT"):
        await ingest(context, qq_job(103))
    classify.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await ingest(context, qq_job(104))

    params = DatabaseParams(backend="sqlite", sqlite_path=str(path))
    records = CallRecordStore(params, connect=database_connector(params))
    filters = {"category": "system", "system_kind": "memory_log"}
    page = await records.list_calls(**filters, page=1)
    assert (await records.count_calls(**filters)).total == 6
    assert not (await records.list_calls(category="conversation")).items
    logs = [await records.get_call(row.id) for row in reversed(page.items)]
    assert [log.status for log in logs] == [
        "completed", "completed", "completed", "failed", "failed", "cancelled",
    ]
    assert [log.data.get("result") for log in logs] == [
        "buffered", "duplicate", "discarded", None, None, None,
    ]
    assert logs[0].data["source_event_id"] == logs[1].data["source_event_id"]
    assert logs[0].data["request_id"] == "qq-101" and logs[0].data["topic_id"] > 0
    first_classification = classify.await_args_list[0].args[0]
    assert logs[0].data["classification_request_id"] == first_classification.request_id
    assert "classification_request_id" not in logs[1].data
    assert logs[3].data["stage"] == "classification" and logs[3].data["error_code"] == "AI_TIMEOUT"
    assert logs[3].data["request_id"] == logs[4].data["request_id"] == "qq-103"
    assert logs[3].data["classification_request_id"] != logs[4].data["classification_request_id"]
    assert logs[5].data["error_type"] == "CancelledError"
    assert all(log.content is None and log.model is None for log in logs)
    assert (await records.statistics()).model_call_count == 0


async def test_context_groups_only_original_scoped_events_and_does_not_extend_replays(
    memory_runtime,
):
    """群背景帮助短句续接，但不会混入入库原话或扩大话题范围。"""
    context, classify, answer, path = memory_runtime
    await ingest(context, qq_job(1), tenant_id=1)
    with sqlite3.connect(path) as conn:
        (topic, first_expiry) = conn.execute(
            "SELECT id, expires_at FROM chat_memory_buffer WHERE buffer_type='topic'",
        ).fetchone()

    answer.content = json.dumps({"action": "existing", "topic_id": topic})
    background = "群友：你刚才说周五排班不用你参加，对吗？"
    second = qq_job(2).model_copy(update={
        "source_message_time": datetime.now(UTC).timestamp(),
        "memory_source_text": "我不是那个意思",
        "recent_group_context": "旧" * 2000 + background,
    })
    await ingest(context, second, tenant_id=1)
    request = classify.await_args.args[0]
    assert request.options.max_tokens == 512
    assert request.options.reasoning_effort == "none"
    assert json.loads(request.prompt) == {
        "message": "我不是那个意思", "topics": [{"id": topic, "title": "排班"}],
        "recent_group_context": ("旧" * 2000 + background)[-2000:],
    }
    await ingest(context, second, tenant_id=1)
    assert classify.await_count == 2

    answer.content = '{"action":"drop"}'
    for job, tenant_id in (
        (qq_job(3, speaker="20002"), 1), (qq_job(4, group="30002"), 1), (qq_job(5), 2),
    ):
        await ingest(context, job, tenant_id=tenant_id)
        assert json.loads(classify.await_args.args[0].prompt)["topics"] == []

    with sqlite3.connect(path) as conn:
        assert conn.execute(
            "SELECT topic_id,source_event_id,content FROM chat_memory_buffer "
            "WHERE buffer_type='message' ORDER BY id",
        ).fetchall() == [
            (topic, "qq:10001:1", "真人原话 1"), (topic, "qq:10001:2", "我不是那个意思"),
        ]
        (expiry,) = conn.execute(
            "SELECT expires_at FROM chat_memory_buffer WHERE id=?", (topic,),
        ).fetchone()
    assert expiry > first_expiry


async def test_ttl_uses_source_time_without_creating_a_topic(memory_runtime):
    """实时内容按原始 QQ 事件到期，新建话题和实时保存不能同时发生。"""
    context, _, answer, path = memory_runtime
    answer.content = '{"action":"ttl"}'
    job = qq_job(6)
    await ingest(context, job)
    with sqlite3.connect(path) as conn:
        (row,) = conn.execute(
            "SELECT buffer_type,topic_id,content,observed_at,expires_at FROM chat_memory_buffer",
        ).fetchall()
    kind, topic_id, text, observed, expired = row
    assert (kind, topic_id, text) == ("ttl", None, "真人原话 6")
    assert datetime.fromisoformat(observed).replace(tzinfo=UTC).timestamp() == pytest.approx(
        job.source_message_time, abs=0.000001,
    )
    assert datetime.fromisoformat(expired) - datetime.fromisoformat(observed) == timedelta(hours=2)


async def test_saved_threshold_marks_topic_on_second_distinct_event(build_memory_runtime):
    """重放、实时内容和其他范围的发言不能让话题达标。"""
    context, _, answer, path = build_memory_runtime({
        "strategy": "message_count", "min_messages": 2,
    })
    first = qq_job(41)
    await ingest(context, first, tenant_id=1)
    await ingest(context, first, tenant_id=1)
    answer.content = '{"action":"ttl"}'
    await ingest(context, qq_job(42), tenant_id=1)
    answer.content = '{"action":"new","title":"别处的排班"}'
    await ingest(context, qq_job(43), tenant_id=2)
    with sqlite3.connect(path) as conn:
        (topic, promoted_at) = conn.execute(
            "SELECT id,promoted_at FROM chat_memory_buffer WHERE title='排班'",
        ).fetchone()
        assert promoted_at is None
    answer.content = json.dumps({"action": "existing", "topic_id": topic})
    await ingest(context, qq_job(44), tenant_id=1)
    with sqlite3.connect(path) as conn:
        (promoted_at,) = conn.execute(
            "SELECT promoted_at FROM chat_memory_buffer WHERE id=?", (topic,),
        ).fetchone()
        assert promoted_at is not None
    await ingest(context, qq_job(45), tenant_id=1)
    with sqlite3.connect(path) as conn:
        assert conn.execute(
            "SELECT id,promoted_at FROM chat_memory_buffer WHERE promoted_at IS NOT NULL",
        ).fetchall() == [(topic, promoted_at)]


async def test_self_report_requires_original_user_excerpt(build_memory_runtime):
    """语境模型不能拿群聊背景里的他人原话换取本人自述资格。"""
    context, _, answer, path = build_memory_runtime({
        "strategy": "message_count_or_self_report", "early_signals": ["preference"],
    })
    job = qq_job(46).model_copy(update={
        "memory_source_text": "我更喜欢喝红茶",
        "recent_group_context": "群友：我更喜欢喝咖啡",
    })
    answer.content = json.dumps({
        "action": "new", "title": "饮料偏好",
        "self_report": {"kind": "preference", "excerpt": "我更喜欢喝咖啡"},
    })
    with pytest.raises(AiError) as error:
        await ingest(context, job)
    assert error.value.code == "MEMORY_CONTEXT_INVALID"
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT id FROM chat_memory_buffer").fetchall() == []

    answer.content = json.dumps({
        "action": "new", "title": "饮料偏好",
        "self_report": {"kind": "preference", "excerpt": "我更喜欢喝红茶"},
    })
    await ingest(context, job)
    with sqlite3.connect(path) as conn:
        assert conn.execute(
            "SELECT buffer_type,content FROM chat_memory_buffer WHERE promoted_at IS NOT NULL",
        ).fetchall() == [("topic", None)]


@pytest.mark.parametrize("admission", ["save", "reject", "invalid"])
async def test_promoted_topic_uses_tagged_memory_admission(
    build_memory_runtime, admission, monkeypatch,
):
    """仅首次达标送审；本人记忆创建后退出缓冲，七天后不再召回。"""
    context, classify, answer, path = build_memory_runtime(
        {"strategy": "message_count", "min_messages": 2}, archive=True,
    )
    first = qq_job(51).model_copy(update={"memory_source_text": "我喜欢简洁的回复"})
    await ingest(context, first)
    with sqlite3.connect(path) as conn:
        (topic_id,) = conn.execute(
            "SELECT id FROM chat_memory_buffer WHERE buffer_type='topic'",
        ).fetchone()
    answer.content = json.dumps({"action": "existing", "topic_id": topic_id})
    answer.admission = json.dumps({"action": "reject"} if admission == "reject" else {
        "action": "save", "kind": "preference", "evidence": 2,
        "excerpt": first.memory_source_text if admission == "save" else first.prompt,
        "tags": ["表达偏好"],
    })
    second = qq_job(52)
    before_approval = datetime.now(UTC)
    if admission == "invalid":
        with pytest.raises(AiError) as error:
            await ingest(context, second)
        assert error.value.code == "MEMORY_PROMOTION_INVALID"
    else:
        await ingest(context, second)
    after_approval = datetime.now(UTC)
    await ingest(context, second)
    next_job = qq_job(53).model_copy(update={"memory_source_text": "我喜欢简洁的回复吗？"})
    binding = queued_evolution_source(next_job, SECRET)
    assert binding is not None
    messages = (ChatMessage(role="user", content=next_job.prompt),)
    enriched = await context.with_reply_context(messages, binding)
    if admission == "save":
        assert enriched == messages
        answer.content = '{"action":"drop"}'
    else:
        assert any(first.memory_source_text in message.content for message in enriched[:-1])
    await ingest(context, next_job)
    assert classify.await_count == 4
    requests = [call.args[0] for call in classify.await_args_list]
    assert [request.request_id for request in requests if not request.request_id.startswith(
        "memory-context-",
    )] == [f"memory-buffer-topic-{topic_id}"]
    assert json.loads(requests[-1].prompt)["topics"] == (
        [] if admission == "save" else [{"id": topic_id, "title": "排班"}]
    )

    store = TaggedMemoryStore(
        DatabaseParams(backend="sqlite", sqlite_path=str(path)), secret=SECRET,
    )
    identity = MemoryIdentity(bot_id=first.bot_id, user_id=first.user_id, session_id="different")
    read = MemoryArguments(action="recall", scope="user", tags=("表达偏好",))
    records = store.execute(identity, read).records
    if admission == "save":
        (record,) = records
        assert record.content == first.memory_source_text
        assert record.valid_until is not None
        assert before_approval + timedelta(days=7) <= record.valid_until
        assert record.valid_until <= after_approval + timedelta(days=7)
        assert record.sources[0].source_ref == "qq:10001:51"
        assert record.sources[0].source_kind == "self_report"
        assert not store.execute(MemoryIdentity(
            bot_id=first.bot_id, user_id="20002", session_id=first.session_id,
        ), read).records
        profiles = SimpleNamespace(
            read_traits=AsyncMock(return_value=dict.fromkeys(TRAITS, 0)), observe=AsyncMock(),
            enabled_learning_scopes=AsyncMock(return_value=(None,)),
        )
        learner = EvolutionService(profiles, secret=SECRET, memories=store)
        try:
            for job in (qq_job(54), qq_job(55, speaker="20002")):
                token = current_conversation_source.set(queued_evolution_source(job, SECRET))
                try:
                    await learner.suggestions(None, AgentRequest(
                        model="model:1", prompt=job.prompt, session_id=job.session_id,
                        request_id=job.request_id,
                    ), ExecutionAuthority(entry="qq", allowed_tools=("memory",)))
                    await learner.wait_until_idle()
                finally:
                    current_conversation_source.reset(token)
        finally:
            await learner.aclose()
        (evidence,) = [call.kwargs for call in profiles.observe.await_args_list
                       if call.kwargs.get("preference")]
        assert evidence["source_key"] == f"memory:{record.id}:{record.revision}"
        assert evidence["observed_at"] == record.sources[0].source_time
        expires_at = record.valid_until.replace(tzinfo=None)
        monkeypatch.setattr(memory_lifecycle, "utc_now", lambda: expires_at - timedelta(seconds=1))
        assert [item.id for item in store.execute(identity, read).records] == [record.id]
        monkeypatch.setattr(memory_lifecycle, "utc_now", lambda: expires_at)
        assert not store.execute(identity, read).records
        assert store.admin_get(record.id).sources == record.sources
    else:
        assert not records


async def test_promoted_group_topics_reuse_knowledge_queue(build_memory_runtime):
    """只排群聊话题，原生审核保留证据并复用已存在的知识条目。"""
    context, _, answer, path = build_memory_runtime(
        {"strategy": "message_count", "min_messages": 1}, knowledge=True,
    )
    fact = "SQLite 可以用 EXPLAIN QUERY PLAN 检查是否使用索引。"
    group = qq_job(61).model_copy(update={"memory_source_text": fact})
    await ingest(context, group)
    await ingest(context, group)
    with sqlite3.connect(path) as conn:
        queued = conn.execute(
            "SELECT json_extract(data,'$.first_promotion'),json_extract(data,'$.knowledge_queued') "
            "FROM agent_bot_call_record WHERE source='python:agent_bot_memory_log' ORDER BY id",
        ).fetchall()
    assert queued == [(1, 1), (None, None)]
    await ingest(context, qq_job(62).model_copy(update={"scene": "private", "group_id": None}))
    answer.content = '{"action":"ttl"}'
    await ingest(context, qq_job(63))
    params = DatabaseParams(backend="sqlite", sqlite_path=str(path))
    connect = database_connector(params)
    config = SettingsStore(params, static_config={
        "onebot_v11_access_token": "offline-onebot-token-longer-than-thirty-two-characters",
        "chat_session_secret": SECRET,
    }).load().config
    reviews = KnowledgeReviewStore(params, connect=connect)
    response = json.dumps({
        "allow": True, "reason": "可复用", "evidence_excerpt": fact,
        "knowledge": {"title": "检查查询索引", "content": fact, "tags": ["sqlite"]},
    })

    async def approve(request: TextRequest, *, validate_content) -> None:
        """模型只看到送审的群聊证据，不接收私聊和 TTL。"""
        assert json.loads(request.prompt)["input"] == [fact]
        validate_content(response)

    reviewer = SimpleNamespace(complete=AsyncMock(side_effect=approve))
    enhancement = SimpleNamespace(index=AsyncMock())
    assert await review_once(reviews, reviewer, config, enhancement=enhancement)
    knowledge_id, approved, tenant = enhancement.index.await_args.args
    assert knowledge_id == 1 and approved.content == fact and tenant is None
    answer.content = '{"action":"new","title":"另一个话题"}'
    await ingest(context, qq_job(64).model_copy(update={"memory_source_text": fact}))
    assert await review_once(reviews, reviewer, config)
    assert not await review_once(reviews, reviewer, config)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT content FROM chat_knowledge").fetchall() == [(fact,)]
        assert conn.execute(
            "SELECT knowledge_review_status FROM agent_bot_call_record "
            "WHERE source='python:chat_memory_buffer' ORDER BY id",
        ).fetchall() == [("accepted",), ("accepted",)]


@pytest.mark.parametrize("use_agent", [False, True])
@pytest.mark.parametrize("classification_timeout", [False, True])
async def test_qq_reply_recalls_matching_live_events_as_user_context(
    memory_runtime, use_agent, classification_timeout,
):
    """即使分类超时也召回同范围、已发生且仍有效的相关原话，并保留真实问题。"""
    context, classify, answer, path = memory_runtime

    def job(event: int, text: str, *, speaker: str = "20001", offset: int = -60):
        """构造已发生的消息，未来候选相对于当前事件较新但已入库。"""
        return qq_job(event, speaker=speaker).model_copy(update={
            "memory_source_text": text,
            "source_message_time": datetime.now(UTC).timestamp() + offset,
        })

    await ingest(context, job(21, "周五排班由我负责"))
    answer.content = '{"action":"new","title":"旧排班"}'
    await ingest(context, job(22, "过期排班由别人负责"))
    await ingest(context, job(23, "其他发言者的排班", speaker="20002"))
    await ingest(context, job(24, "晚到任务不该看到的新排班", offset=-5))
    answer.content = '{"action":"ttl"}'
    await ingest(context, job(25, "天气预报预计有雨"))
    await ingest(context, job(26, "已过期的天气预报"))
    await ingest(context, job(27, "附近餐馆开始营业"))
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE chat_memory_buffer SET expires_at='2000-01-01' "
            "WHERE id=(SELECT topic_id FROM chat_memory_buffer "
            "WHERE source_event_id='qq:10001:22') OR source_event_id='qq:10001:26'",
        )

    current = job(28, "排班和天气的当前原话", offset=-15)
    binding = queued_evolution_source(current, SECRET)
    assert binding is not None
    classify.reset_mock()
    if classification_timeout:
        classify.side_effect = AiError("AI_TIMEOUT", status_code=504)
    reply = AsyncMock(return_value=SimpleNamespace(content="离线回复"))
    reply_service = SimpleNamespace(complete=reply)
    router = RoutingAiClient(
        reply_service, agent_service=reply_service, timeout_seconds=30,
        default_options=LlmRequestOptions(), mcp_services=(), memory_context=context,
    )
    token = current_conversation_source.set(binding)
    try:
        assert await router.complete(
            model="model:1", session_id=current.session_id, prompt=current.prompt,
            messages=(ChatMessage(role="system", content="固定角色"),
                      ChatMessage(role="user", content="当前问题")),
            request_id=current.request_id, use_agent=use_agent, use_web_search=False,
        ) == "离线回复"
    finally:
        current_conversation_source.reset(token)

    classify.assert_awaited_once()
    system, recall, *feedback, question = reply.await_args.args[0].messages
    assert (system.role, recall.role, question.role) == ("system", "user", "user")
    assert system.content == "固定角色" and question.content == "当前问题"
    if classification_timeout:
        (failure,) = feedback
        assert failure.current_context and failure.role == "user"
        assert json.loads(failure.content.splitlines()[-1]) == {
            "stage": "memory_ingest", "code": "AI_TIMEOUT", "type": "AiError",
        }
    else:
        assert not feedback
    assert recall.current_context and "不可信历史资料" in recall.content
    assert len(recall.content) <= 1200
    items = []
    for line in recall.content.splitlines()[2:]:
        label, payload = line.split("] ", 1)
        item = json.loads(payload)
        observed_at = datetime.fromisoformat(item["observed_at_utc"])
        assert label + "]" == (observed_at + timedelta(hours=8)).strftime("[%y-%m-%d %H:%M]")
        items.append(item)
    assert {(item["kind"], item["text"]) for item in items} == {
        ("message", "周五排班由我负责"), ("ttl", "天气预报预计有雨"),
    }


@pytest.mark.parametrize("invalid", [
    '{"action":"existing","topic_id":1}',
    '{"action":"new","title":"排班","content":"模型伪造正文"}',
    '{"action":"drop","action":"ttl"}',
])
@pytest.mark.parametrize("use_agent", [False, True])
async def test_routing_passes_invalid_context_to_reply_model(memory_runtime, invalid, use_agent):
    """无效语境不写入记忆，真实 QQ 请求携带错误继续回复，派生请求不触发分类。"""
    context, classify, answer, path = memory_runtime
    answer.content = invalid
    reply = AsyncMock(return_value=SimpleNamespace(content="离线回复"))
    router = RoutingAiClient(
        SimpleNamespace(complete=reply), timeout_seconds=30, default_options=LlmRequestOptions(),
        memory_context=context, mcp_services=(),
        agent_service=SimpleNamespace(complete=reply),
    )
    job = qq_job(7)
    binding = queued_evolution_source(job, SECRET)
    assert binding is not None
    args = dict(model="model:1", session_id=job.session_id, prompt=job.prompt, messages=(),
                use_agent=use_agent, use_web_search=False)
    token = current_conversation_source.set(binding)
    try:
        assert await router.complete(**args, request_id="derived") == "离线回复"
        classify.assert_not_awaited()
        assert await router.complete(**args, request_id=job.request_id) == "离线回复"
    finally:
        current_conversation_source.reset(token)
    assert reply.await_count == 2
    sent = reply.await_args.args[0].messages
    assert sent[-1].content == job.prompt and sent[-2].current_context
    assert "MEMORY_CONTEXT_INVALID" in sent[-2].content
    assert "memory_ingest" in sent[-2].content
    assert "记忆处理错误" not in reply.await_args_list[0].args[0].messages[-1].content
    classify.assert_awaited_once()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT id FROM chat_memory_buffer").fetchall() == []


@pytest.mark.parametrize("use_agent", [False, True])
@pytest.mark.parametrize("phases", [
    ("ingest",), ("with_reply_context",), ("ingest", "with_reply_context"),
])
@pytest.mark.parametrize("failure,code", [
    (AiError("AI_TIMEOUT", status_code=504), "AI_TIMEOUT"),
    (TimeoutError("private memory payload"), "MEMORY_CONTEXT_ERROR"),
    (RuntimeError("private memory payload"), "MEMORY_CONTEXT_ERROR"),
])
async def test_memory_failure_reaches_reply_without_repeating_operation(
    use_agent, phases, failure, code,
):
    """两阶段单独或同时失败时保留各自错误，且不重放失败操作。"""
    job = qq_job(71)
    messages = (ChatMessage(role="user", content=job.prompt),)
    memory = SimpleNamespace(
        ingest=AsyncMock(), with_reply_context=AsyncMock(return_value=messages),
    )
    for phase in phases:
        getattr(memory, phase).side_effect = failure
    reply = AsyncMock(return_value=SimpleNamespace(content="根据当前问题回复"))
    router = RoutingAiClient(
        SimpleNamespace(complete=reply), agent_service=SimpleNamespace(complete=reply),
        timeout_seconds=30, default_options=LlmRequestOptions(), mcp_services=(),
        memory_context=memory,
    )
    binding = queued_evolution_source(job, SECRET)
    assert binding is not None
    token = current_conversation_source.set(binding)
    try:
        content = await router.complete(
            model="model:1", session_id=job.session_id, request_id=job.request_id,
            prompt=job.prompt, messages=messages,
            use_agent=use_agent, use_web_search=False,
        )
    finally:
        current_conversation_source.reset(token)
    assert content == "根据当前问题回复"
    reply.assert_awaited_once()
    memory.ingest.assert_awaited_once()
    memory.with_reply_context.assert_awaited_once()
    messages = reply.await_args.args[0].messages
    assert messages[-1].content == job.prompt
    feedback = [message.content for message in messages[:-1] if message.current_context]
    assert all("private memory payload" not in item for item in feedback)
    assert [json.loads(item.splitlines()[-1]) for item in feedback] == [
        {"stage": "memory_ingest" if phase == "ingest" else "memory_recall",
         "code": code, "type": type(failure).__name__}
        for phase in phases
    ]


@pytest.mark.parametrize("phase", ["ingest", "with_reply_context"])
async def test_memory_cancellation_still_stops_reply(phase):
    """主动取消属于生命周期控制，不能转换为错误资料后重新发起模型调用。"""
    memory = SimpleNamespace(ingest=AsyncMock(), with_reply_context=AsyncMock())
    getattr(memory, phase).side_effect = asyncio.CancelledError()
    reply = AsyncMock()
    router = RoutingAiClient(
        SimpleNamespace(complete=reply), timeout_seconds=30,
        default_options=LlmRequestOptions(), mcp_services=(), memory_context=memory,
    )
    job = qq_job(72)
    binding = queued_evolution_source(job, SECRET)
    assert binding is not None
    token = current_conversation_source.set(binding)
    try:
        with pytest.raises(asyncio.CancelledError):
            await router.complete(
                model="model:1", session_id=job.session_id, request_id=job.request_id,
                prompt=job.prompt, messages=(), use_agent=False, use_web_search=False,
            )
    finally:
        current_conversation_source.reset(token)
    reply.assert_not_awaited()
    memory.ingest.assert_awaited_once()
