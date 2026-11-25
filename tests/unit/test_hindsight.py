"""离线验证外部索引的作用域、引用返回和真实失败。"""

import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest

from agent_bot.database import database_connector
from agent_bot.integrations.hindsight import HindsightIndex
from agent_bot.knowledge.contracts import KnowledgeCreate, KnowledgeSearchArguments
from agent_bot.knowledge.enhancement import KnowledgeEnhancement, knowledge_version
from agent_bot.knowledge.errors import KnowledgeError
from agent_bot.knowledge.store import KnowledgeStore
from agent_bot.settings import DatabaseParams


@pytest.mark.asyncio
async def test_hindsight_recall_only_returns_scoped_local_refs() -> None:
    """同一 bank 中的另一个作用域、无来源事实和重复命中不挤占本地候选名额。"""
    documents: dict[str, str] = {}

    def respond(request: httpx.Request) -> httpx.Response:
        """模拟共用一个 bank 的写入及返回各作用域混合结果的外部服务。"""
        body = json.loads(request.content)
        if request.url.path == "/v1/default/banks/memory/memories":
            assert body["async"] is False
            for item in body["items"]:
                assert item["document_id"].startswith(item["tags"][0] + ":")
                documents[item["content"]] = item["document_id"]
            return httpx.Response(200, json={"success": True, "async": False,
                                            "bank_id": "memory", "items_count": len(body["items"])})
        assert request.url.path == "/v1/default/banks/memory/memories/recall"
        assert body["tags_match"] == "all_strict"
        assert documents["甲版"].startswith(body["tags"][0] + ":")
        return httpx.Response(200, json={"results": [
            {"document_id": documents["乙版"], "text": "另一个作用域"},
            {"text": "没有文档来源的事实"},
            {"document_id": documents["甲版"], "text": "外部正文不应返回"},
            {"document_id": documents["甲版"]},
            {"document_id": documents["另一条"]},
            {"document_id": documents["超限"]},
        ]})

    async with httpx.AsyncClient(base_url="https://example.test",
                                 transport=httpx.MockTransport(respond)) as client:
        index = HindsightIndex(client, bank_id="memory")
        await index.index("scope-a", {"7:v2": "甲版", "8:v1": "另一条", "9:v1": "超限"})
        await index.index("scope-b", {"7:v2": "乙版"})
        assert await index.search("scope-a", "偏好", limit=2) == ("7:v2", "8:v1")


@pytest.mark.asyncio
async def test_hindsight_does_not_count_queued_index_as_complete() -> None:
    """外部返回接收回执时，模块显式报告未完成索引。"""

    def respond(request: httpx.Request) -> httpx.Response:
        """模拟意外的异步回执。"""
        return httpx.Response(200, json={"success": True, "async": True, "bank_id": "memory",
                                        "items_count": 1, "operation_id": "queued"})

    async with httpx.AsyncClient(base_url="https://example.test",
                                 transport=httpx.MockTransport(respond)) as client:
        index = HindsightIndex(client, bank_id="memory")
        with pytest.raises(RuntimeError, match="未确认本批索引完成"):
            await index.index("scope-a", {"7:v2": "甲版"})


@pytest.mark.asyncio
async def test_hindsight_recall_surfaces_service_failure() -> None:
    """查询失败与没有候选分开，单次调用不会重试。"""
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        """记录收到的查询并模拟服务不可用。"""
        requests.append(request)
        return httpx.Response(503)

    async with httpx.AsyncClient(base_url="https://example.test",
                                 transport=httpx.MockTransport(respond)) as client:
        index = HindsightIndex(client, bank_id="memory")
        with pytest.raises(httpx.HTTPStatusError) as error:
            await index.search("scope-a", "偏好", limit=2)
        assert error.value.response.status_code == 503
        assert len(requests) == 1


@pytest.fixture
def knowledge_database(tmp_path):
    """创建专用于外部召回边界的临时业务库。"""
    script = Path(__file__).resolve().parents[2] / 'sql/agent_bot_init.sqlite.sql'
    path = tmp_path / 'hindsight.sqlite3'
    with sqlite3.connect(path) as conn:
        conn.executescript(script.read_text(encoding='utf-8'))
    return DatabaseParams(backend='sqlite', sqlite_path=str(path))


async def test_enhanced_knowledge_recalls_only_current_local_content(knowledge_database):
    """外部召回扩展关键词范围，返回结果仍以本地正文和删除状态为准。"""
    params = knowledge_database
    documents: list[dict] = []
    extra: list[str] = []
    unavailable = False

    def respond(request: httpx.Request) -> httpx.Response:
        """模拟外部返回多余或伪造的候选与正文。"""
        if unavailable:
            return httpx.Response(503)
        body = json.loads(request.content)
        if request.url.path.endswith('/recall'):
            tag = body['tags'][0]
            assert documents[0]['tags'] == [tag]
            return httpx.Response(200, json={'results': [
                {'document_id': f'{tag}:{ref}'} for ref in extra
            ] + [{'document_id': doc['document_id'], 'text': '伪造外部正文'}
                 for doc in documents]})
        documents.extend(body['items'])
        return httpx.Response(200, json={'success': True, 'async': False,
                                        'bank_id': 'memory', 'items_count': len(body['items'])})

    @asynccontextmanager
    async def connect():
        """调用真实 REST 适配器，HTTP 由本地替身处理。"""
        async with httpx.AsyncClient(base_url='https://hindsight.example.test',
                                     transport=httpx.MockTransport(respond)) as client:
            yield HindsightIndex(client, bank_id='memory')

    enhancement = KnowledgeEnhancement(connect, secret='offline-secret')
    store = KnowledgeStore(params, connect=database_connector(params), enhancement=enhancement)
    entry = await store.create(KnowledgeCreate(
        title='数据库索引', content='本地正文', tags=['sqlite'],
    ))
    stale = await store.create(KnowledgeCreate(title='另一条', content='已修订', tags=['sqlite']))
    extra.extend((f'knowledge:{stale.id}:{knowledge_version(stale.title, "旧版本")}',
                  f'knowledge:9999999999999999999:{"a" * 64}'))
    await enhancement.index(entry.id, entry, None)
    assert documents[0]['content'] == '数据库索引\n本地正文'
    args = KnowledgeSearchArguments(query='查询计划', tags=['sqlite'])
    (match,) = await store.search(args)
    assert match.id == entry.id and match.content == entry.content
    await store.delete(entry.id)
    assert await store.search(args) == ()
    unavailable = True
    with pytest.raises(KnowledgeError) as error:
        await store.search(args)
    assert error.value.code == 'KNOWLEDGE_INDEX_SEARCH_FAILED'
