"""为已审核知识衔接可替换的外部索引，本地知识始终负责正文与权限。"""

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from functools import partial
from typing import TYPE_CHECKING, Protocol

import httpx
from pydantic import ValidationError

from agent_bot.integrations.hindsight import HindsightReceiptError, hindsight_connection
from agent_bot.knowledge.contracts import KnowledgeCreate
from agent_bot.knowledge.errors import KnowledgeError

if TYPE_CHECKING:
    from agent_bot.config import RuntimeConfig

_REF = re.compile(r"knowledge:([1-9][0-9]{0,18}):([a-f0-9]{64})")


class KnowledgeIndex(Protocol):
    """增强端只接收命名空间与索引文本，返回可在本地重新验证的引用。"""

    async def index(self, scope_id: str, documents: Mapping[str, str]) -> None:
        """索引已经通过审核的条目。"""

    async def search(self, scope_id: str, query: str, *, limit: int) -> tuple[str, ...]:
        """返回当前范围的候选引用。"""


def knowledge_version(title: str, content: str) -> str:
    """引用绑定正文和标题，过期或来自其他实例的远端命中不能覆盖本地。"""
    return hashlib.sha256(json.dumps((title, content), ensure_ascii=False).encode()).hexdigest()


class KnowledgeEnhancement:
    """把现有知识条目与增强接口相连，外部正文不会进入回复或工具结果。"""

    def __init__(
        self, connect: Callable[[], AbstractAsyncContextManager[KnowledgeIndex]], *, secret: str,
    ) -> None:
        """调用时打开与释放客户端，密钥用于分隔部署与租户命名空间。"""
        self._connect, self._secret = connect, secret.encode()

    @classmethod
    def from_config(cls, config: "RuntimeConfig") -> "KnowledgeEnhancement | None":
        """默认没有外部增强；启用时使用明确选择的 Hindsight REST 地址。"""
        url = config.chat_memory_hindsight_url
        if url is None:
            return None
        bank = config.chat_memory_hindsight_bank
        assert bank is not None
        credential = config.chat_memory_hindsight_api_key
        return cls(partial(hindsight_connection, str(url), bank,
                           credential.get_secret_value() if credential is not None else None),
                   secret=config.chat_session_secret.get_secret_value())

    def _scope(self, tenant_id: int | None) -> str:
        """不向索引披露真实租户 ID，仅用稳定匿名范围匹配同一批资料。"""
        return hmac.new(self._secret, f"knowledge:{tenant_id}".encode(), hashlib.sha256).hexdigest()

    async def index(self, id: int, item: KnowledgeCreate, tenant_id: int | None) -> None:
        """在本地知识提交后写外部索引，外部错误不会撤销已确认的本地条目。"""
        ref = f"knowledge:{id}:{knowledge_version(item.title, item.content)}"
        try:
            async with self._connect() as index:
                await index.index(self._scope(tenant_id), {ref: f"{item.title}\n{item.content}"})
        except (httpx.HTTPError, ValidationError, HindsightReceiptError) as error:
            raise KnowledgeError("KNOWLEDGE_INDEX_FAILED", status_code=502) from error

    async def search(self, query: str, tenant_id: int | None) -> dict[int, set[str]]:
        """只保留合法的本地条目标识及版本，SQL 读取后还会复核权限和删除状态。"""
        try:
            async with self._connect() as index:
                refs = await index.search(self._scope(tenant_id), query, limit=16)
        except (httpx.HTTPError, ValidationError) as error:
            raise KnowledgeError("KNOWLEDGE_INDEX_SEARCH_FAILED", status_code=502) from error
        results: dict[int, set[str]] = {}
        for ref in refs:
            match = _REF.fullmatch(ref)
            if match is not None and (id := int(match[1])) < 2**63:
                results.setdefault(id, set()).add(match[2])
        return results
