"""知识只增只读，记忆修订与遗忘遵循管理员认证和版本边界。"""

import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from agent_bot.admin.application_runtime import ApplicationRuntimeProvider
from agent_bot.admin.config import AdminConfig
from agent_bot.admin.routes import install_admin
from agent_bot.core.lifecycle import RuntimeLeaseGate
from agent_bot.database import database_connector, initialize_database
from agent_bot.integrations.tagged_memory_store import TaggedMemoryStore
from agent_bot.knowledge.review import KnowledgeReviewStore
from agent_bot.knowledge.store import KnowledgeStore
from agent_bot.memory.buffer import MemoryBufferStore
from agent_bot.memory.promotion import PromotionPolicy
from agent_bot.plugins.manager import PluginManager
from agent_bot.services.tagged_memory import MemoryArguments, MemoryIdentity
from agent_bot.settings import DatabaseParams

TOKEN = "offline-knowledge-admin-password"
HEADERS = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture
async def knowledge_api(tmp_path, admin_store, admin_runtime):
    """通过正式管理适配器访问隔离数据库，验证路由所需能力确实由适配器提供。"""
    params = DatabaseParams(backend="sqlite", sqlite_path=str(tmp_path / "admin.db"))
    initialize_database(params)
    connect = database_connector(params)
    host = SimpleNamespace(
        config=admin_runtime.config, revision=admin_runtime.revision,
        database_params=params, database_pool=SimpleNamespace(connect=connect),
        lease=RuntimeLeaseGate().lease, is_ready=admin_runtime.is_ready,
        state=SimpleNamespace(ai_client=SimpleNamespace(python_service=None, agent_service=None)),
        media_resources=None, knowledge_store=KnowledgeStore(params, connect=connect),
        tagged_memory_store=TaggedMemoryStore(params, secret="offline-memory"),
    )
    app = FastAPI()
    runtime = ApplicationRuntimeProvider(host, PluginManager([], []))
    install_admin(app, admin_store, runtime, AdminConfig(token=TOKEN))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://offline"
    ) as api:
        yield api, params


async def test_knowledge_and_memory_routes_require_admin_auth(knowledge_api):
    """所有目录和详情都安装到同一认证路由，不因新增页面而开放原文。"""
    api, _ = knowledge_api
    for path in (
        "knowledge", "knowledge/count", "knowledge-tags",
        "memories", "memory-tags", "memory-scopes", "memory-buffer/topics",
        "memory-buffer/statistics",
    ):
        assert (await api.get("/api/v1/" + path)).status_code == 401
        assert (await api.get("/api/v1/" + path, headers=HEADERS)).status_code == 200


async def test_buffer_statistics_count_only_live_topics_and_realtime_items(knowledge_api):
    """有效话题分开统计达标资格，过期记录和话题附属消息不增加存量。"""
    api, params = knowledge_api
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=2)
    buffer = MemoryBufferStore(params)
    scope = "a" * 64
    await buffer.create_topic(scope, "未达标话题", now=now)
    await buffer.create_topic(scope, "过期话题", now=old)
    await buffer.append_message(
        scope, None, "topic-event", "话题证据", observed_at=now, now=now,
        new_title="已达标话题", promotion_policy=PromotionPolicy(
            strategy="message_count", min_messages=1,
        ),
    )
    await buffer.put_ttl(
        scope, "realtime", "实时内容", observed_at=now, now=now, ttl=timedelta(hours=2),
    )
    await buffer.put_ttl(
        scope, "old-realtime", "过期实时内容", observed_at=old, now=old, ttl=timedelta(hours=2),
    )
    response = await api.get("/api/v1/memory-buffer/statistics", headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json() == {"topic_count": 2, "eligible_topic_count": 1, "realtime_count": 1}


async def test_buffer_topic_only_exposes_verified_live_archive_targets(knowledge_api):
    """只有持有新增回执的话题退出临时列表，授权详情仍能追溯归档。"""
    api, params = knowledge_api
    endpoint = "/api/v1/memory-buffer/topics"
    empty = await api.get(endpoint, params={"page": 1, "limit": 1}, headers=HEADERS)
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"items": [], "next_cursor": None, "total": 0}
    now = datetime.now(timezone.utc)
    buffer = MemoryBufferStore(params)
    policy = PromotionPolicy(strategy="message_count", min_messages=1)
    old = await buffer.create_topic("c" * 64, "过期话题", now=now - timedelta(days=2))
    event, quote = "qq:10001:1", "我一直使用中文回答"
    first = await buffer.append_message(
        "a" * 64, None, event, quote, observed_at=now, now=now,
        new_title="有回执的话题", promotion_policy=policy,
    )
    duplicate = await buffer.append_message(
        "b" * 64, None, event, quote, observed_at=now, now=now,
        new_title="另一范围的同源事件", promotion_policy=policy,
    )
    assert first.promoted is not None and duplicate.promoted is not None
    topic_id = first.promoted.id
    assert (await api.get(f"{endpoint}/{topic_id}")).status_code == 401
    assert (await api.get(f"{endpoint}/{old}", headers=HEADERS)).status_code == 404
    response = await api.get(endpoint, params={"page": 1, "limit": 1}, headers=HEADERS)
    assert response.status_code == 200, response.text
    listing = response.json()
    assert listing["total"] == 2 and len(listing["items"]) == 1
    assert "content" not in listing["items"][0] and "scope_id" not in listing["items"][0]
    identity = MemoryIdentity(
        bot_id="10001", user_id="10002", session_id="offline", source_event_id=event,
        source_text=quote, source_time=now,
    )
    memories = TaggedMemoryStore(params, secret="offline-memory")
    (saved,) = memories.execute(identity, MemoryArguments(
        action="save", scope="user", kind="preference", key="中文",
        content=quote, tags=("语言",), source_excerpt=quote, observed_at=now,
        retention_reason="stable_preference", operation_id=f"topic-admission:{topic_id}",
    )).records
    response = await api.get(endpoint, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 1
    assert [item["id"] for item in response.json()["items"]] == [duplicate.promoted.id]
    stats = await api.get("/api/v1/memory-buffer/statistics", headers=HEADERS)
    assert stats.status_code == 200, stats.text
    assert stats.json() == {"topic_count": 1, "eligible_topic_count": 1, "realtime_count": 0}
    review = KnowledgeReviewStore(params, connect=database_connector(params))
    await review.enqueue_topic(first.promoted, session_id="offline", tenant_id=None)
    detail = (await api.get(f"{endpoint}/{topic_id}", headers=HEADERS)).json()
    assert detail["topic"]["promoted_at"] is not None
    assert detail["messages"][0]["source_event_id"] == event
    assert detail["memory_ids"] == [saved.id]
    assert detail["knowledge_status"] == "pending" and detail["knowledge_id"] is None
    other = (await api.get(f"{endpoint}/{duplicate.promoted.id}", headers=HEADERS)).json()
    assert other["memory_ids"] == [] and other["knowledge_status"] is None

    unchanged = memories.execute(identity, MemoryArguments(
        action="save", scope="user", kind="preference", key="中文",
        content=quote, tags=("语言",), source_excerpt=quote, observed_at=now,
        retention_reason="stable_preference", valid_until=now + timedelta(days=7),
        operation_id=f"topic-admission:{duplicate.promoted.id}",
    ))
    assert unchanged.status == "unchanged" and unchanged.records[0].valid_until is None
    kept = await api.get(endpoint, headers=HEADERS)
    assert kept.status_code == 200 and kept.json()["total"] == 1

    with pytest.raises(LookupError, match="已归档"):
        await buffer.append_message(
            "a" * 64, topic_id, "qq:10001:2", "后续消息", observed_at=now, now=now,
            promotion_policy=policy,
        )

    result = await api.post("/api/v1/knowledge", headers=HEADERS, json={
        "title": "可信目标", "content": "通用方法", "tags": ["方法"],
    })
    knowledge_id = result.json()["id"]
    with sqlite3.connect(params.sqlite_path) as connection:
        connection.execute(
            "UPDATE agent_bot_call_record SET data=json_set(data,'$.knowledge_review.status',"
            "'accepted','$.knowledge_review.knowledge_id',?) WHERE source_id=?",
            (knowledge_id, str(topic_id)),
        )
    detail = (await api.get(f"{endpoint}/{topic_id}", headers=HEADERS)).json()
    assert detail["knowledge_status"] == "accepted" and detail["knowledge_id"] == knowledge_id
    deleted = await api.delete(f"/api/v1/knowledge/{knowledge_id}", headers=HEADERS)
    assert deleted.status_code == 204
    detail = (await api.get(f"{endpoint}/{topic_id}", headers=HEADERS)).json()
    assert detail["knowledge_status"] == "accepted" and detail["knowledge_id"] is None


async def test_knowledge_direct_page_and_independent_filtered_count(knowledge_api):
    """统计路由先于整数详情路由匹配，筛选规范化与旧游标保持一致。"""
    api, _ = knowledge_api
    for title in ("部署一", "部署二", "部署三"):
        response = await api.post("/api/v1/knowledge", headers=HEADERS, json={
            "title": title, "content": "正文", "tags": ["部署"],
        })
        assert response.status_code == 201
    response = await api.get("/api/v1/knowledge?limit=1&page=2&tag=部署", headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["items"][0]["title"] == "部署二"
    response = await api.get(
        "/api/v1/knowledge/count?query=%20部署%20&tag=%20部署%20", headers=HEADERS,
    )
    assert response.status_code == 200 and response.json() == {"total": 3}
    cursor = (await api.get("/api/v1/knowledge?limit=1", headers=HEADERS)).json()["next_cursor"]
    for params in ({"page": 0}, {"page": 1, "cursor": cursor}):
        response = await api.get("/api/v1/knowledge", headers=HEADERS, params=params)
        assert response.status_code == 422


async def test_knowledge_stays_read_only_and_memory_patch_requires_revision(knowledge_api):
    """知识禁止编辑，记忆不能通过无版本的 PATCH 或任意 PUT 覆盖当前事实。"""
    api, _ = knowledge_api
    for path in ("knowledge/1", "memories/1"):
        for method in ("PATCH", "PUT"):
            expected = 422 if path == "memories/1" and method == "PATCH" else 405
            assert (
                await api.request(
                    method, "/api/v1/" + path, headers=HEADERS, json={"content": "覆盖"}
                )
            ).status_code == expected


async def test_admin_create_delete_and_conflicts(knowledge_api):
    """新增、同键拒绝和删除结果对用户明确可见，不静默恢复记忆。"""
    api, _ = knowledge_api
    item = await api.post(
        "/api/v1/knowledge",
        headers=HEADERS,
        json={"title": "说明", "content": "中文内容", "tags": ["部署"]},
    )
    assert item.status_code == 201
    id = item.json()["id"]
    assert (await api.delete(f"/api/v1/knowledge/{id}", headers=HEADERS)).status_code == 204
    assert (await api.get(f"/api/v1/knowledge/{id}", headers=HEADERS)).status_code == 404
    body = {
        "scope": "user",
        "bot_id": "10001",
        "target": "10002",
        "key": "偏好",
        "content": "原文",
        "tags": ["语言"],
    }
    first = await api.post("/api/v1/memories", headers=HEADERS, json=body)
    assert first.status_code == 201
    duplicate = await api.post(
        "/api/v1/memories", headers=HEADERS, json={**body, "content": "新文"}
    )
    assert duplicate.status_code == 409
    id = first.json()["id"]
    assert (await api.get(f"/api/v1/memories/{id}", headers=HEADERS)).json()["content"] == "原文"
    deleted = await api.delete(
        f"/api/v1/memories/{id}?expected_revision={first.json()['revision']}", headers=HEADERS,
    )
    assert deleted.status_code == 204
    assert (await api.post("/api/v1/memories", headers=HEADERS, json=body)).status_code == 409


async def test_missing_knowledge_schema_does_not_break_status(knowledge_api):
    """缺表只拒绝知识请求，基础状态和原有记忆管理保持可用。"""
    api, params = knowledge_api
    with sqlite3.connect(params.sqlite_path) as db:
        db.execute("DROP TABLE chat_knowledge_tag")
        db.execute("DROP TABLE chat_knowledge")
    response = await api.get("/api/v1/knowledge", headers=HEADERS)
    assert response.status_code == 503
    assert response.json()["code"] == "KNOWLEDGE_NOT_INITIALIZED"
    assert (await api.get("/api/v1/status", headers=HEADERS)).status_code == 200
    assert (await api.get("/api/v1/memories", headers=HEADERS)).status_code == 200


async def test_memory_scope_titles_use_known_directory_and_update_without_rewriting(knowledge_api):
    """管理员标题来自已知目录；昵称变化只改变显示，不改记忆和匿名授权标识。"""
    api, params = knowledge_api
    with sqlite3.connect(params.sqlite_path) as db:
        db.execute(
            "INSERT INTO chat_group_member (bot_id,group_id,user_id,group_name,nickname,card) "
            "VALUES (?,?,?,?,?,?)", ("10001", "20001", "30001", "读书群", "小明", "群名片"),
        )
    response = await api.post("/api/v1/memories", headers=HEADERS, json={
        "scope": "user", "bot_id": "10001", "target": "30001",
        "key": "语言", "content": "喜欢中文", "tags": ["语言"],
    })
    assert response.status_code == 201
    item = response.json()
    assert item["scope_title"] == "小明 (30001) · 机器人 10001"
    scopes = (await api.get("/api/v1/memory-scopes", headers=HEADERS)).json()
    assert scopes[0]["scope_title"] == item["scope_title"]
    assert (await api.get("/api/v1/memories", headers=HEADERS)).json()["items"][0][
        "scope_title"
    ] == item["scope_title"]
    with sqlite3.connect(params.sqlite_path) as db:
        db.execute("UPDATE chat_group_member SET nickname=?", ("新昵称",))
    detail = (await api.get(f"/api/v1/memories/{item['id']}", headers=HEADERS)).json()
    assert detail["scope_title"] == "新昵称 (30001) · 机器人 10001"
    assert detail["scope_id"] == item["scope_id"] and detail["content"] == item["content"]
    unauthorized = await api.get("/api/v1/memory-scopes")
    assert unauthorized.status_code == 401 and "新昵称" not in unauthorized.text
