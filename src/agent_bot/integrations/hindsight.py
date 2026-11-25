"""通过 Hindsight REST API 增强检索，本地记录及其版本仍由调用方管理。"""

import hashlib
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr


class HindsightReceiptError(RuntimeError):
    """远端响应成功但没有确认本次落索引。"""


@asynccontextmanager
async def hindsight_connection(
    url: str, bank: str, api_key: str | None,
) -> AsyncIterator["HindsightIndex"]:
    """直接访问管理员指定的 API，不读取环境代理或跟随重定向。"""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key is not None else {}
    async with httpx.AsyncClient(
        base_url=url, headers=headers, timeout=15, trust_env=False,
    ) as client:
        yield HindsightIndex(client, bank_id=bank)


class _IndexReceipt(BaseModel):
    """索引回执必须能区分本批完成和异步提交。"""

    success: StrictBool
    asynchronous: StrictBool = Field(alias="async")
    bank_id: StrictStr
    items_count: StrictInt


class _RecallHit(BaseModel):
    """没有源文档的外部命中无法关联本地记录。"""

    document_id: StrictStr | None = None


class _RecallResponse(BaseModel):
    """仅解析候选引用，外部正文不会传给上层。"""

    results: list[_RecallHit]


def _scope_tag(scope_id: str) -> str:
    """用调用方提供的隔离范围给标签和文档 ID 加命名空间。"""
    if not scope_id.strip():
        raise ValueError("Hindsight 增强需要明确的作用域")
    return "agentbot-scope:" + hashlib.sha256(scope_id.encode()).hexdigest()


class HindsightIndex:
    """借用调用方配置的异步 HTTP 客户端，独立提供外部索引写入和检索。"""

    def __init__(self, client: httpx.AsyncClient, *, bank_id: str) -> None:
        """绑定管理员指定的 bank；连接和凭据的生命周期由调用方负责。"""
        if not bank_id.strip() or bank_id in {".", ".."} or "/" in bank_id:
            raise ValueError("无效的 Hindsight bank ID")
        self._bank_id = bank_id
        self._client = client
        self._path = f"/v1/default/banks/{quote(bank_id, safe='')}/memories"

    async def index(self, scope_id: str, documents: Mapping[str, str]) -> None:
        """批量索引已允许外发的正文，映射键是调用方提供的本地版本引用。"""
        tag = _scope_tag(scope_id)
        if not documents or any(
            not ref.strip() or not text.strip() for ref, text in documents.items()
        ):
            raise ValueError("Hindsight 索引需要非空的本地引用和正文")
        response = await self._client.post(
            self._path,
            json={
                # 等待本次索引结果；可由调用方在独立同步任务中执行。
                "async": False,
                "items": [
                    {"document_id": f"{tag}:{ref}", "content": text, "tags": [tag]}
                    for ref, text in documents.items()
                ],
            },
            follow_redirects=False,
        )
        response.raise_for_status()
        receipt = _IndexReceipt.model_validate_json(response.content)
        if (
            not receipt.success or receipt.asynchronous or receipt.bank_id != self._bank_id
            or receipt.items_count != len(documents)
        ):
            raise HindsightReceiptError("Hindsight 未确认本批索引完成")

    async def search(self, scope_id: str, query: str, *, limit: int) -> tuple[str, ...]:
        """返回按外部相关度排列的本地引用，由调用方复核权限、版本与有效期。"""
        tag = _scope_tag(scope_id)
        if not query.strip() or limit < 1:
            raise ValueError("Hindsight 召回需要非空查询和正数上限")
        response = await self._client.post(
            self._path + "/recall",
            json={"query": query, "tags": [tag], "tags_match": "all_strict",
                  "budget": "low", "max_tokens": 1024},
            follow_redirects=False,
        )
        response.raise_for_status()
        hits = _RecallResponse.model_validate_json(response.content).results
        prefix = f"{tag}:"
        refs: dict[str, None] = {}
        for hit in hits:
            document_id = hit.document_id
            if document_id is not None and document_id.startswith(prefix):
                ref = document_id.removeprefix(prefix)
                if ref.strip():
                    refs[ref] = None
                    if len(refs) == limit:
                        break
        return tuple(refs)
