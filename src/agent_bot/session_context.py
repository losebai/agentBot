"""单会话一行的持久上下文；短事务合并接收事件、确认发送和有界摘要，无会话 TTL。"""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from collections.abc import Callable, Sequence
from contextlib import closing, suppress
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypeVar

import pymysql

from agent_bot.ai.context import DEFAULT_CONTEXT_MAX_CHARS, QQ_TIME_PREFIX_CHARS
from agent_bot.ai.database import query
from agent_bot.database import database_connector
from agent_bot.memory_store import ChatMemoryStoreError
from agent_bot.models import ChatMessage
from agent_bot.sent_messages import SentMessageUncertainError
from agent_bot.services.chat_timing import chat_stage
from agent_bot.settings import DatabaseParams
from agent_bot.state import (
    ConversationContext,
    ConversationEvent,
    ConversationTurn,
    MemoryCompression,
    MemorySummary,
    validate_request_id,
)

_T = TypeVar("_T")
_TABLE = "chat_session_context"
_MAX_CONTENT_CHARS = 1_032_000
_MODEL_MESSAGE_CHARS = 32_000
EMPTY_MEMORY_FACTS_JSON = '{"schema_version":1,"entries":[],"source_integrity":"unknown"}'


@dataclass(frozen=True, slots=True)
class SessionContextPolicy:
    """独立控制摘要与按百分比提前压缩，历史硬上限不受两个开关影响。"""

    history_turns: int
    max_history_chars: int
    memory_enabled: bool
    max_memory_chars: int
    max_context_chars: int = DEFAULT_CONTEXT_MAX_CHARS
    compression_threshold_percent: float = 95
    compression_enabled: bool = True

    def __post_init__(self) -> None:
        """策略无效时立即失败，不能静默回退到另一种会话保留规则。"""
        if self.history_turns < 0:
            raise ValueError("history turns cannot be negative")
        if (
            self.max_history_chars <= 0 or self.max_memory_chars <= 0
            or self.max_context_chars <= 0
        ):
            raise ValueError("session context limits must be positive")
        if not 0 < self.compression_threshold_percent <= 100:
            raise ValueError("context compression threshold must be between 0 and 100 percent")


@dataclass(frozen=True, slots=True)
class ContextDelivery:
    """确认发送的不可变快照；历史已裁切时回执仍保留，正文为空。"""

    delivery_id: str
    request_id: str | None
    content: str
    material_ids: tuple[str, ...]
    created_at: datetime
    message_id: str | None = None


@dataclass(slots=True)
class _Session:
    """单次锁内读取的可变快照，不跨事务缓存消息或版本。"""

    session_id: str
    generation_id: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    memory: str = ""
    memory_revision: int = 0
    memory_facts: dict[str, Any] = field(
        default_factory=lambda: json.loads(EMPTY_MEMORY_FACTS_JSON),
    )
    legacy_memory_summary: str = ""
    changed: bool = False
    metadata: dict[str, Any] = field(default_factory=lambda: {
        "deliveries": {}, "requests": {}, "next_sequence": 0,
    })


class SessionContextStore:
    """每次写入在数据库锁内读新行再合并；普通消息不使用乐观版本锁。"""

    def __init__(
        self, params: DatabaseParams, *, policy: SessionContextPolicy,
        connect: Callable[..., Any] | None = None, clock: Callable[[], datetime] | None = None,
        summary_filter: Callable[[Any, str, tuple[dict, ...]], tuple[dict, ...]] | None = None,
    ) -> None:
        """仅绑定已有数据库；新表由显式初始化或升级创建，普通调用不执行 DDL。"""
        self.params = params
        self.connect = connect or database_connector(params)
        self._policy = policy
        self._clock = clock or (lambda: datetime.now(UTC))
        self._summary_filter = summary_filter

    @property
    def policy(self) -> SessionContextPolicy:
        """暴露当前不可变策略，构建待发布快照时不得提前修改活动仓库。"""
        return self._policy

    @property
    def history_turns(self) -> int:
        """供调用方读取当前历史窗口，不影响发送幂等身份。"""
        return self._policy.history_turns

    @property
    def max_history_chars(self) -> int:
        """返回模型可见历史预算，完整素材仍由素材仓库保留。"""
        return self._policy.max_history_chars

    def update_policy(self, policy: SessionContextPolicy) -> None:
        """热刷新只更换后续操作策略，不删除会话或覆盖数据库当前内容。"""
        self._policy = policy

    def context(
        self, session_id: str, *, exclude_request_id: str | None = None,
    ) -> ConversationContext:
        """读取当前历史，仅排除本请求已登记的用户事件，保留真实助手通知。"""
        _validate_session(session_id)
        validate_request_id(exclude_request_id)

        def read(connection: Any) -> ConversationContext:
            """只读当前一行，历史窗口裁切仅作用于此次模型副本。"""
            session = self._read(connection, session_id, include_metadata=False)
            if session is None:
                return ConversationContext(memory="", messages=())
            messages = []
            if self.history_turns:
                for event in sorted(session.messages, key=_event_order):
                    if event["role"] == "user" and (
                        exclude_request_id is not None
                        and event["request_id"] == exclude_request_id
                    ):
                        continue
                    message_time = (event["created_at"] if event.get("delivery_id")
                                    else event.get("message_time"))
                    content = self._preview(event, with_time=message_time is not None)
                    if content:
                        messages.append(ChatMessage(
                            role=event["role"], content=content,
                            history_request_id=event["request_id"],
                            history_time=datetime.fromisoformat(message_time).replace(tzinfo=UTC)
                            if message_time is not None else None,
                        ))
                total = sum(len(message.content) for message in messages)
                while messages and (
                    len(messages) > self.history_turns * 2 or total > self.max_history_chars
                ):
                    total -= len(messages.pop(0).content)
            return ConversationContext(
                memory=self._memory_for_model(connection, session)
                if self._policy.memory_enabled else "",
                messages=tuple(messages), generation_id=session.generation_id,
            )

        return self._transaction(read, read_only=True)

    def ensure_generation(self, session_id: str) -> str:
        """已有会话只读代际，避免每次生成和发送前锁住并重写全部历史回执。"""
        _validate_session(session_id)
        row = self._transaction(
            lambda connection: query(
                connection, f"SELECT generation_id FROM {_TABLE} WHERE session_id=%s",
                (session_id,), one=True,
            ), read_only=True,
        )
        if row is not None:
            return row["generation_id"]
        # 首次创建仍由唯一键仲裁，不能用进程缓存覆盖其他实例刚创建的代际。
        return self._merge(session_id, lambda session: session.generation_id)

    def record_received(
        self, session_id: str, content: str, *, request_id: str,
        created_at: datetime | None = None, generation_id: str | None = None,
        source: dict[str, str] | None = None,
        message_time: datetime | None = None,
        no_reply_reason: str | None = None,
    ) -> MemoryCompression | None:
        """登记原文与独立的来源时间；重复登记只读回执，不用接收时间代替来源。"""
        _validate_content(content)
        validate_request_id(request_id)
        if request_id is None:
            raise ValueError("received message requires a request id")
        if generation_id is not None:
            _validate_generation(generation_id)
        at = _utc(created_at) if created_at is not None else self._now()
        bound_source = _validate_source(source)
        if no_reply_reason is not None and (
            not no_reply_reason.strip() or len(no_reply_reason) > 200
        ):
            raise ValueError("invalid no reply reason")
        identity = _digest(content)

        def existing(connection: Any) -> bool:
            """发送准备重复登记时只读单个回执，不排队等待同会话写锁。"""
            with chat_stage("session_received_lookup"):
                row = query(connection, f"SELECT generation_id,"
                            f"JSON_EXTRACT(deliveries_json,%s) AS receipt FROM {_TABLE} "
                            "WHERE session_id=%s",
                            (_json_path("requests", request_id), session_id), one=True)
            if row is None:
                return False
            if generation_id is not None and generation_id != row["generation_id"]:
                return True
            if row["receipt"] is None:
                return False
            receipt = json.loads(row["receipt"])
            if receipt["user_hash"] != identity or receipt.get("source", {}) != bound_source:
                raise ValueError("received message identity conflicts")
            return no_reply_reason is None

        _validate_session(session_id)
        if self._transaction(existing, read_only=True):
            return None

        def append(session: _Session) -> MemoryCompression | None:
            """接收去重独立于消息窗口，裁切或清空不能恢复旧请求的写入权限。"""
            if generation_id is not None and generation_id != session.generation_id:
                return None
            receipt = session.metadata["requests"].get(request_id)
            if receipt is not None:
                if receipt["user_hash"] != identity or receipt.get("source", {}) != bound_source:
                    raise ValueError("received message identity conflicts")
                if no_reply_reason is not None:
                    return self._finish_request(
                        session, request_id, no_reply_reason=no_reply_reason,
                    )
                return None
            session.metadata["requests"][request_id] = {
                "generation_id": session.generation_id, "user_hash": identity,
                "committed": False, "active": True,
                "source": bound_source,
            }
            time_fields = (
                {"message_time": _utc(message_time).isoformat(timespec="microseconds")}
                if message_time is not None else {}
            )
            self._append(session, "user", content, request_id, at,
                         source=bound_source, **time_fields)
            if no_reply_reason is not None:
                return self._finish_request(session, request_id, no_reply_reason=no_reply_reason)
            return self._compact(session)

        return self._merge(session_id, append)

    def commit_exchange(
        self, session_id: str, user: str, assistant: str, *, request_id: str | None = None,
    ) -> MemoryCompression | None:
        """兼容旧轮次提交；已登记的输入不重复，真实发送存在时不伪造整段回答。"""
        validate_request_id(request_id)
        _validate_content(user)
        _validate_content(assistant)

        def append(session: _Session) -> MemoryCompression | None:
            """回执在窗口外仍有效，清空前已开始的请求不能借迟到提交污染新代际。"""
            receipts = session.metadata["requests"]
            receipt = receipts.get(request_id) if request_id is not None else None
            if receipt is not None and receipt["generation_id"] != session.generation_id:
                return None
            # 迁移可只恢复旧发送回执；缺少旧接收行也不能把稳定任务身份当作新提问。
            if request_id is not None and receipt is None and any(
                delivery["request_id"] == request_id
                and delivery["generation_id"] != session.generation_id
                for delivery in session.metadata["deliveries"].values()
            ):
                return None
            identity = _digest(user, assistant)
            if receipt is not None and receipt["committed"]:
                if receipt.get("commit_hash") != identity:
                    raise ValueError("conversation request identity conflicts")
                return None
            if receipt is None:
                receipt = {"generation_id": session.generation_id, "user_hash": _digest(user)}
                self._append(session, "user", user, request_id, self._now())
                if request_id is not None:
                    receipts[request_id] = receipt
            receipt.update(committed=True, commit_hash=identity, active=False)
            session.changed = True
            tracked_delivery = any(
                delivery["generation_id"] == session.generation_id
                and delivery["request_id"] == request_id
                for delivery in session.metadata["deliveries"].values()
            ) if request_id is not None else False
            # 请求已进入显式发送协议后，只能由平台确认落助手事件，未知占位也不能伪造成功。
            if not tracked_delivery:
                self._append(session, "assistant", assistant, request_id, self._now(),
                             origin="exchange")
            return self._compact(session)

        return self._merge(session_id, append)

    def apply_memory(self, compression: MemoryCompression, summary: str | MemorySummary) -> bool:
        """只仲裁压缩结果的代际和快照；不因普通消息追加而拒绝它们或摘要。"""
        if not self._policy.memory_enabled:
            return False
        structured = summary if isinstance(summary, MemorySummary) else MemorySummary(
            ({"kind": "context", "subject_id": "unknown", "content": summary.strip(),
              "source_event_refs": [], "memory_refs": [], "observed_at": None},),
            source_integrity="unknown",
        )
        if isinstance(summary, str) and not summary.strip():
            return False

        def apply(session: _Session) -> bool:
            """相同快照只替换一次，后续压缩或清空会使旧结果明确失效。"""
            if (
                session.generation_id != compression.generation_id
                or session.memory_revision != compression.revision
                or session.metadata.get("compression_pending") != _compression_key(compression)
            ):
                return False
            session.memory_facts = _facts_document(structured)
            session.memory_facts["entries"] = list(_bounded_entries(
                structured.entries, self._policy.max_memory_chars,
            ))
            session.memory = _render_memory(structured.entries, self._policy.max_memory_chars)
            session.metadata.pop("compression_pending", None)
            session.changed = True
            return True

        return self._merge(
            compression.session_id, apply, create=False, missing=False, validate_memory=True,
        )

    def clear(self, session_id: str) -> bool:
        """更换代际并清空消息摘要，保留全部发送和请求身份，禁止清空后重复发送。"""
        def reset(session: _Session) -> bool:
            """旧占位允许完成审计，但新代际不接收其助手事件。"""
            session.generation_id = uuid.uuid4().hex
            session.messages.clear()
            session.memory = ""
            session.memory_facts = json.loads(EMPTY_MEMORY_FACTS_JSON)
            session.legacy_memory_summary = ""
            session.memory_revision += 1
            session.metadata.pop("compression_pending", None)
            session.changed = True
            return True

        return self._merge(session_id, reset, create=False, missing=False)

    def compact(
        self, session_id: str, *, history_max_chars: int | None = None,
    ) -> MemoryCompression | None:
        """独立通知或策略变化后收紧窗口，并可落盘 Agent 的有效历史水位。"""
        if history_max_chars is not None and history_max_chars <= 0:
            raise ValueError("history max chars must be positive")
        return self._merge(
            session_id,
            lambda session: self._compact(session, history_max_chars=history_max_chars),
            create=False,
        )

    def finish_request(
        self, session_id: str, request_id: str, *, no_reply_reason: str | None = None,
        failure_reason: str | None = None,
    ) -> MemoryCompression | None:
        """终态解除保护；未投递时可注明不回复原因，内部状态不能冒充助手发送。"""
        validate_request_id(request_id)
        if request_id is None:
            raise ValueError("finished request requires a request id")
        if no_reply_reason is not None and (
            not no_reply_reason.strip() or len(no_reply_reason) > 200
        ):
            raise ValueError("invalid no reply reason")
        if failure_reason is not None and (
            not failure_reason.strip() or len(failure_reason) > 200
        ):
            raise ValueError("invalid failure reason")

        def finish(session: _Session) -> MemoryCompression | None:
            """只标记已登记请求，旧代际的终态不能重新创建消息或摘要。"""
            return self._finish_request(
                session, request_id, no_reply_reason=no_reply_reason, failure_reason=failure_reason,
            )

        return self._merge(session_id, finish, create=False)

    def _finish_request(
        self, session: _Session, request_id: str, *, no_reply_reason: str | None = None,
        failure_reason: str | None = None,
    ) -> MemoryCompression | None:
        """接收即沉默与后续终态共用状态变更，普通群消息只需一次写事务。"""
        if failure_reason is not None:
            for event in session.messages:
                if (event["request_id"] == request_id and event["role"] == "user"
                        and "failure_reason" not in event):
                    event["failure_reason"] = failure_reason
                    session.changed = True
        if no_reply_reason is not None and not any(
            delivery["request_id"] == request_id
            and delivery["generation_id"] == session.generation_id
            for delivery in session.metadata["deliveries"].values()
        ) and not any(
            event["request_id"] == request_id and event["role"] == "assistant"
            for event in session.messages
        ):
            # 仅给已有本代际用户事件加状态；重复结束不追加行，重置后也不会复活旧输入。
            for event in session.messages:
                if (event["request_id"] == request_id and event["role"] == "user"
                        and "no_reply_reason" not in event):
                    event["no_reply_reason"] = no_reply_reason
                    session.changed = True
        receipt = session.metadata["requests"].get(request_id)
        if receipt is None:
            return None
        if receipt.get("active") is not False:
            receipt["active"] = False
            session.changed = True
        return self._compact(session)

    def claim_delivery(
        self, session_id: str, generation_id: str, delivery_id: str,
        request_id: str | None, message_id: str | None, content: str,
        material_ids: tuple[str, ...], *, allow_empty_content: bool = False,
    ) -> ContextDelivery | None:
        """网络发送前占位；仅表情回执可登记空正文，其他消息仍须有正文。"""
        _validate_delivery(
            generation_id, delivery_id, request_id, message_id, content, material_ids,
            allow_empty_content=allow_empty_content,
        )

        def claim(session: _Session) -> ContextDelivery | None:
            """同一会话行锁仲裁发送者，事务内不等待平台网络。"""
            deliveries = session.metadata["deliveries"]
            identity = _delivery_identity(
                session_id, generation_id, request_id, content, material_ids,
            )
            existing = deliveries.get(delivery_id)
            if existing is not None:
                _check_delivery_identity(existing, identity)
                if existing["status"] != "sent":
                    raise SentMessageUncertainError("sent message delivery outcome is uncertain")
                return self._delivery(session, delivery_id)
            # 清空聊天不撤销此前授权的后台发送；确认时仍按原代际隔离模型上下文。
            deliveries[delivery_id] = {
                "generation_id": generation_id, "request_id": request_id,
                "message_id": message_id, "material_ids": list(material_ids),
                "identity": identity, "status": "pending", "content": content,
                "created_at": self._now().isoformat(timespec="microseconds"),
            }
            session.changed = True
            return None

        return self._merge(session_id, claim)

    def finish_delivery(
        self, session_id: str, delivery_id: str, message_id: str | None,
    ) -> ContextDelivery:
        """平台确认后落一次助手事件，旧代际的完成只更新回执。"""
        _validate_delivery_id(delivery_id)
        _validate_message_id(message_id)

        def finish(session: _Session) -> ContextDelivery:
            """确认和裁切在同一行事务提交，客户端重试不会追加第二份正文。"""
            delivery = session.metadata["deliveries"].get(delivery_id)
            if delivery is None:
                raise ValueError("sent message delivery was not claimed")
            if delivery["status"] == "sent":
                if delivery["message_id"] != message_id:
                    raise ValueError("sent message delivery receipt conflicts")
                return self._delivery(session, delivery_id)
            content = delivery.pop("content")
            delivery.update(status="sent", message_id=message_id,
                            created_at=self._now().isoformat(timespec="microseconds"))
            session.changed = True
            if delivery["generation_id"] == session.generation_id:
                self._remove_exchange(session, delivery["request_id"])
                self._append(
                    session, "assistant", content, delivery["request_id"],
                    datetime.fromisoformat(delivery["created_at"]),
                    material_ids=delivery["material_ids"], delivery_id=delivery_id,
                    message_id=message_id,
                )
                self._compact(session)
            return self._delivery(session, delivery_id)

        result = self._merge(session_id, finish, create=False)
        if result is None:
            raise ValueError("sent message delivery was not claimed")
        return result

    def record(
        self, session_id: str, generation_id: str, delivery_id: str,
        request_id: str | None, message_id: str | None, content: str,
        material_ids: tuple[str, ...],
    ) -> bool:
        """导入已确认发送；代际不符返回假，重复身份不追加消息。"""
        _validate_delivery(
            generation_id, delivery_id, request_id, message_id, content, material_ids,
        )

        def record(session: _Session) -> bool:
            """直接确认仍按正文身份去重，不能将未知占位伪装为发送成功。"""
            if generation_id != session.generation_id:
                return False
            deliveries = session.metadata["deliveries"]
            identity = _delivery_identity(
                session_id, generation_id, request_id, content, material_ids,
            )
            existing = deliveries.get(delivery_id)
            if existing is not None:
                _check_delivery_identity(existing, identity)
                if existing["status"] != "sent":
                    raise SentMessageUncertainError("sent message delivery outcome is uncertain")
                if existing["message_id"] != message_id:
                    raise ValueError("sent message delivery receipt conflicts")
                return False
            at = self._now()
            deliveries[delivery_id] = {
                "generation_id": generation_id, "request_id": request_id,
                "message_id": message_id, "material_ids": list(material_ids),
                "identity": identity, "status": "sent",
                "created_at": at.isoformat(timespec="microseconds"),
            }
            self._remove_exchange(session, request_id)
            self._append(session, "assistant", content, request_id, at,
                         material_ids=material_ids, delivery_id=delivery_id, message_id=message_id)
            self._compact(session)
            return True

        return self._merge(session_id, record, create=False, missing=False)

    def pending_deliveries(self, session_id: str, generation_id: str) -> tuple[str, ...]:
        """按原代际列未确认占位供已有平台回执对账，旧任务也绝不自动网络重发。"""
        _validate_session(session_id)
        _validate_generation(generation_id)

        def read(connection: Any) -> tuple[str, ...]:
            """只取回执列并在线程解码，避免服务器再次解析整个大 JSON 文档。"""
            with chat_stage("session_pending_read"):
                row = query(
                    connection, f"SELECT deliveries_json FROM {_TABLE} WHERE session_id=%s",
                    (session_id,), one=True,
                )
            if row is None:
                return ()
            with chat_stage("session_pending_decode"):
                deliveries = json.loads(row["deliveries_json"])["deliveries"]
                return tuple(identity for identity, delivery in deliveries.items()
                             if delivery["generation_id"] == generation_id
                             and delivery["status"] == "pending")

        return self._transaction(read, read_only=True)

    def list_messages(
        self, session_id: str, generation_id: str, limit: int = 100,
    ) -> tuple[ContextDelivery, ...]:
        """从统一消息流读取当前代际的确认发送，不再拼接独立出站表。"""
        _validate_session(session_id)
        _validate_generation(generation_id)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("sent message limit must be between 1 and 100")

        def read(connection: Any) -> tuple[ContextDelivery, ...]:
            """只返回仍在消息窗口中的完整正文，按事件时间及锁内顺序稳定排列。"""
            session = self._read(connection, session_id)
            if session is None or session.generation_id != generation_id:
                return ()
            events = [event for event in sorted(session.messages, key=_event_order)
                      if event.get("delivery_id")]
            return tuple(self._delivery(session, event["delivery_id"]) for event in events[-limit:])

        return self._transaction(read, read_only=True)

    def import_history(
        self, session_id: str, *, generation_id: str, memory_summary: str,
        events: Sequence[dict[str, Any]],
    ) -> bool:
        """显式迁移一次插入完整会话；已有新行不覆盖，坏事件不会留下半行历史。"""
        _validate_session(session_id)
        _validate_generation(generation_id)
        if not isinstance(memory_summary, str):
            raise ValueError("invalid session context memory")
        session = _Session(session_id, generation_id, legacy_memory_summary=memory_summary)
        for event in events:
            role, content = event["role"], event["content"]
            if role not in {"user", "assistant"}:
                raise ValueError("invalid session context role")
            _validate_content(content)
            request_id = validate_request_id(event.get("request_id"))
            created_at = _utc(event["created_at"])
            materials = event.get("material_ids", ())
            if role == "user":
                if request_id is not None:
                    previous = session.metadata["requests"].get(request_id)
                    identity = _digest(content)
                    if previous is not None:
                        if previous["user_hash"] != identity:
                            raise ValueError("received message identity conflicts")
                        continue
                    session.metadata["requests"][request_id] = {
                        "generation_id": generation_id, "user_hash": identity, "committed": False,
                        "active": False,
                    }
                self._append(session, role, content, request_id, created_at, material_ids=materials)
                continue
            delivery_generation = event.get("generation_id", generation_id)
            delivery_id = event.get("delivery_id") or _digest(
                "legacy-assistant", session_id, delivery_generation, request_id,
                created_at.isoformat(timespec="microseconds"), content,
                session.metadata["next_sequence"],
            )
            message_id = event.get("message_id")
            _validate_delivery(
                delivery_generation, delivery_id, request_id, message_id, content, materials,
            )
            status = event.get("status", "sent")
            if status not in {"sent", "pending"}:
                raise ValueError("invalid session context delivery status")
            identity = _delivery_identity(
                session_id, delivery_generation, request_id, content, materials,
            )
            previous = session.metadata["deliveries"].get(delivery_id)
            if previous is not None:
                _check_delivery_identity(previous, identity)
                if previous["status"] != status or previous["message_id"] != message_id:
                    raise ValueError("sent message delivery receipt conflicts")
                continue
            delivery = {
                "generation_id": delivery_generation, "request_id": request_id,
                "message_id": message_id, "material_ids": list(materials),
                "identity": identity, "status": status,
                "created_at": created_at.isoformat(timespec="microseconds"),
            }
            session.metadata["deliveries"][delivery_id] = delivery
            if status == "pending":
                delivery["content"] = content
            elif delivery_generation == session.generation_id:
                self._append(session, role, content, request_id, created_at,
                             material_ids=materials, delivery_id=delivery_id, message_id=message_id)
        session.messages.sort(key=_event_order)
        self._compact(session)
        now = self._now()

        def insert(connection: Any) -> bool:
            """完整数据只经唯一键原子插入一次，迁移与普通首次写入不能相互覆盖。"""
            with connection.cursor() as cursor:
                cursor.execute(
                    f"INSERT IGNORE INTO {_TABLE} (session_id,generation_id,messages_json,"
                    "memory_summary,memory_revision,deliveries_json,create_time,update_time,"
                    "memory_facts_json,legacy_memory_summary) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (session_id, session.generation_id, _json(session.messages), session.memory,
                     session.memory_revision, _json(session.metadata), now, now,
                     _json(session.memory_facts), session.legacy_memory_summary),
                )
                return cursor.rowcount == 1

        return self._transaction(insert)

    def _merge(
        self, session_id: str, operation: Callable[[_Session], _T], *,
        create: bool = True, missing: Any = None,
        validate_memory: bool = False,
    ) -> _T:
        """写前取得行锁，每次重新读合并；不把消息更新变成版本比较失败。"""
        _validate_session(session_id)

        def write(connection: Any) -> _T:
            """首次创建使用唯一键排他仲裁，避免 MySQL 读空行后升级锁死锁。"""
            if create:
                now = self._now()
                with chat_stage("session_db_lock", operation="ensure_row"):
                    query(connection, f"INSERT INTO {_TABLE} "
                          "(session_id,generation_id,messages_json,"
                          "memory_summary,memory_revision,deliveries_json,create_time,update_time,"
                          "memory_facts_json,legacy_memory_summary) "
                          "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
                          "session_id=VALUES(session_id)",
                          (session_id, uuid.uuid4().hex, "[]", "", 0,
                           _json(_Session(session_id, "").metadata), now, now,
                           EMPTY_MEMORY_FACTS_JSON, ""))
            session = self._read(connection, session_id, lock=True)
            if session is None:
                return missing
            before = _session_values(session)
            # 对可变回执保存事务内副本，只把本次变化的条目发回数据库。
            # 不删除旧回执，历史裁切或重启后仍可判断已发送身份。
            metadata_before = deepcopy(session.metadata)
            result = operation(session)
            # 返回值为 None 也可能已经追加用户消息；显式变更标记区分它与幂等命中。
            if not session.changed:
                return result
            if validate_memory and result:
                entries = tuple(session.memory_facts["entries"])
                if self._summary_filter is not None:
                    entries = self._summary_filter(connection, session.session_id, entries)
                else:
                    entries = tuple(entry for entry in entries if not entry.get("memory_refs"))
                session.memory_facts["entries"] = list(entries)
                session.memory = _render_memory(entries, self._policy.max_memory_chars)
            with chat_stage("session_db_serialize"):
                session.messages.sort(key=_event_order)
                changed = {key: value for key, value in _session_values(session).items()
                           if value != before[key]}
                assignments = [f"{key}=%s" for key in changed]
                values = list(changed.values())
                expression, parameters = _metadata_update(metadata_before, session.metadata)
                if parameters:
                    assignments.append(f"deliveries_json={expression}")
                    values.extend(parameters)
                assignments.append("update_time=%s")
                values.extend((self._now(), session_id))
            with chat_stage("session_db_write"):
                query(connection, f"UPDATE {_TABLE} SET {','.join(assignments)} "
                      "WHERE session_id=%s", tuple(values))
            return result

        return self._transaction(write)

    def _read(
        self, connection: Any, session_id: str, *, lock: bool = False,
        include_metadata: bool = True,
    ) -> _Session | None:
        """写入读取最新完整行；模型历史不加载持续增长的请求及发送回执。"""
        columns = ("session_id,generation_id,messages_json,memory_summary,memory_revision,"
                   "memory_facts_json,legacy_memory_summary")
        if include_metadata:
            columns += ",deliveries_json"
        with chat_stage("session_db_lock" if lock else "session_db_read", operation="read_row"):
            row = query(connection, f"SELECT {columns} FROM {_TABLE} WHERE session_id=%s"
                        + (" FOR UPDATE" if lock else ""), (session_id,), one=True)
        if row is None:
            return None
        return _Session(session_id=row["session_id"], generation_id=row["generation_id"],
                        messages=json.loads(row["messages_json"]), memory=row["memory_summary"],
                        memory_revision=row["memory_revision"],
                        memory_facts=json.loads(row["memory_facts_json"])
                        if row["memory_facts_json"] is not None
                        else json.loads(EMPTY_MEMORY_FACTS_JSON),
                        legacy_memory_summary=row["legacy_memory_summary"]
                        if row["legacy_memory_summary"] is not None else "",
                        metadata=json.loads(row["deliveries_json"]) if include_metadata else {})

    def _transaction(self, operation: Callable[[Any], _T], *, read_only: bool = False) -> _T:
        """只读操作不抢 SQLite 写锁；写入仍保留事务，阶段日志区分连接及提交等待。"""
        try:
            with chat_stage("session_db_connect"):
                connection = self.connect(
                    host=self.params.host, port=self.params.port, user=self.params.user,
                    password=self.params.password, database=self.params.database, charset="utf8mb4",
                    cursorclass=pymysql.cursors.DictCursor, autocommit=read_only,
                    connect_timeout=5, read_timeout=10, write_timeout=10,
                )
            with closing(connection):
                if not read_only:
                    with chat_stage("session_db_begin"):
                        connection.begin()
                try:
                    result = operation(connection)
                    if not read_only:
                        with chat_stage("session_db_commit"):
                            connection.commit()
                    return result
                except BaseException:
                    # 读取超时会由驱动关闭连接；清理失败不能覆盖最初的 2013 等错误码。
                    with suppress(pymysql.Error):
                        connection.rollback()
                    raise
        except (pymysql.DatabaseError, pymysql.InterfaceError) as error:
            raise ChatMemoryStoreError("session context database operation failed") from error

    def _now(self) -> datetime:
        """两种数据库均使用无时区 UTC 时间，模型排序不受本机时区影响。"""
        return _utc(self._clock())

    def _append(
        self, session: _Session, role: str, content: str, request_id: str | None,
        created_at: datetime, *, material_ids: Sequence[str] = (), **extra: Any,
    ) -> None:
        """锁内分配单调序号作为同一事件时间的确定次序，助手通知不虚构用户。"""
        sequence = session.metadata["next_sequence"]
        session.changed = True
        session.metadata["next_sequence"] = sequence + 1
        session.messages.append({
            "id": uuid.uuid4().hex, "role": role, "content": content, "request_id": request_id,
            "created_at": _utc(created_at).isoformat(timespec="microseconds"),
            "material_ids": list(material_ids), "sequence": sequence, **extra,
        })

    def _delivery(self, session: _Session, delivery_id: str) -> ContextDelivery:
        """已裁切正文不复制到回执；即使重置，身份与确认标识仍可阻止再次发送。"""
        delivery = session.metadata["deliveries"][delivery_id]
        content = next((event["content"] for event in session.messages
                        if event.get("delivery_id") == delivery_id), "")
        return ContextDelivery(
            delivery_id=delivery_id, request_id=delivery["request_id"], content=content,
            material_ids=tuple(delivery["material_ids"]),
            created_at=datetime.fromisoformat(delivery["created_at"]),
            message_id=delivery["message_id"],
        )

    @staticmethod
    def _remove_exchange(session: _Session, request_id: str | None) -> None:
        """真实分段到达时替换兼容整段，防止已发文本与模型摘要同时进入上下文。"""
        if request_id is not None:
            session.messages[:] = [event for event in session.messages
                                   if not (event.get("origin") == "exchange"
                                           and event["request_id"] == request_id)]

    def _preview(self, event: dict[str, Any], *, with_time: bool = False) -> str:
        """模型副本先预留时间标签，再裁剪正文，保留素材标识和原调用失败说明。"""
        content = _context_content(event)
        message_limit = _MODEL_MESSAGE_CHARS - (QQ_TIME_PREFIX_CHARS if with_time else 0)
        maximum = min(message_limit, self.max_history_chars)
        if len(content) <= maximum:
            return content
        footer = "\n[内容已截断]"
        if event["material_ids"]:
            footer = ("\n[内容已截断，可使用 material_get 读取完整素材；素材 ID："
                      + ", ".join(event["material_ids"]) + "]")
        # 超长原文裁切仍保留原调用失败说明，不能把失败误认成成功。
        footer += content[len(event["content"]):]
        if len(footer) > maximum and event["material_ids"]:
            return ""
        if len(footer) > maximum:
            footer = ""
        return content[:maximum - len(footer)] + footer

    def _compact(
        self, session: _Session, *, history_max_chars: int | None = None,
    ) -> MemoryCompression | None:
        """阈值或有效历史上限触发批量裁剪，记忆开关独立决定是否生成摘要。"""
        session.messages.sort(key=_event_order)
        maximum = self.history_turns * 2
        total = sum(len(self._preview(event)) for event in session.messages)
        effective_history_max_chars = min(
            self.max_history_chars,
            history_max_chars if history_max_chars is not None else self.max_history_chars,
        )
        threshold_chars = max(1, math.ceil(
            self._policy.max_context_chars * self._policy.compression_threshold_percent / 100,
        ))
        # 自动压缩关闭时忽略百分比阈值，但显式有效历史上限仍必须执行。
        threshold_reached = self._policy.compression_enabled and total >= threshold_chars
        if (
            len(session.messages) <= maximum and total <= effective_history_max_chars
            and not threshold_reached
        ):
            return None
        target = max(1, maximum // 2) if maximum else 0
        # 无论是否生成摘要都留出增长空间，避免到达上限后每轮移动历史开头。
        # 关闭记忆时百分比不参与裁剪，只按有效历史字符上限计算低水位。
        high_chars = (
            min(effective_history_max_chars, threshold_chars)
            if self._policy.compression_enabled else effective_history_max_chars
        )
        target_chars = max(1, high_chars // 2)
        protected = {request_id for request_id, receipt in session.metadata["requests"].items()
                     if receipt.get("active") is True}
        evicted = []
        remaining = []
        count = len(session.messages)
        for event in session.messages:
            if event["request_id"] not in protected and (
                count > target or total > target_chars
            ):
                total -= len(self._preview(event))
                count -= 1
                evicted.append(event)
            else:
                remaining.append(event)
        session.messages = remaining
        if evicted:
            session.changed = True
        if not evicted or not self._policy.memory_enabled:
            return None
        turns = []
        for event in evicted:
            if event["role"] == "user":
                turns.append(ConversationTurn(_context_content(event), "", event["request_id"]))
            elif turns and not turns[-1].assistant and turns[-1].request_id == event["request_id"]:
                user = turns.pop()
                turns.append(ConversationTurn(user.user, event["content"], event["request_id"]))
            else:
                turns.append(ConversationTurn("", event["content"], event["request_id"]))
        session.memory_revision += 1
        compression = MemoryCompression(
            session_id=session.session_id, revision=session.memory_revision,
            previous_memory=session.memory, turns=tuple(turns), generation_id=session.generation_id,
            events=tuple(ConversationEvent(
                id=event["id"], role=event["role"], content=_context_content(event),
                request_id=event["request_id"], created_at=event["created_at"],
                source=event.get("source", {}),
            ) for event in evicted),
            previous_facts=tuple(session.memory_facts["entries"]),
        )
        fallback = MemorySummary(tuple(session.memory_facts["entries"]) + tuple({
            "kind": "context", "subject_id": event.source.get("speaker_id", "unknown"),
            "content": event.source.get("source_text", event.content),
            "source_event_refs": [event.source.get("source_event_id", event.id)],
            "source_request_refs": [event.request_id] if event.request_id else [],
            "source_kind": event.source.get("source_kind", event.role)
            if event.role != "assistant" else "assistant", "memory_refs": [],
            "observed_at": event.created_at, "status": "unverified",
        } for event in compression.events
            if event.source.get("source_text", event.content)), source_integrity="unverified")
        session.memory_facts = _facts_document(fallback)
        session.memory_facts["entries"] = list(_bounded_entries(
            fallback.entries, self._policy.max_memory_chars,
        ))
        session.memory = _render_memory(fallback.entries, self._policy.max_memory_chars)
        session.metadata["compression_pending"] = _compression_key(compression)
        return compression

    def _memory_for_model(self, connection: Any, session: _Session) -> str:
        """只有结构化条目进入模型；关联记忆在读取时按当前授权版本重新复核。"""
        entries = tuple(session.memory_facts["entries"])
        if self._summary_filter is not None:
            entries = self._summary_filter(connection, session.session_id, entries)
        else:
            # 缺少生命周期仓库集成时宁可省略关联事实，不能把旧正文重新注入。
            entries = tuple(entry for entry in entries if not entry.get("memory_refs"))
        return _render_memory(entries, self._policy.max_memory_chars)


def _context_content(event: dict[str, Any]) -> str:
    """只渲染正文与原调用失败说明；未回复原因留在内部状态。"""
    content = event["content"]
    if reason := event.get("failure_reason"):
        content += f"\n[宿主记录：原调用失败；{reason}。后续失败说明不代表原请求成功。]"
    return content


def _session_values(session: _Session) -> dict[str, Any]:
    """仅序列化有界历史和摘要，供事务比较哪些列发生变化。"""
    return {
        "generation_id": session.generation_id, "messages_json": _json(session.messages),
        "memory_summary": session.memory, "memory_revision": session.memory_revision,
        "memory_facts_json": _json(session.memory_facts),
        "legacy_memory_summary": session.legacy_memory_summary,
    }


def _json_path(*keys: str) -> str:
    """JSON 路径按对象键引用，路径与值均使用数据库参数，不拼接请求到 SQL。"""
    return "$" + "".join("." + json.dumps(key, ensure_ascii=False) for key in keys)


def _metadata_update(before: dict, after: dict) -> tuple[str, list[Any]]:
    """按单个请求/投递回执生成增量；JSON_SET 保留条目内部的 null 和布尔类型。"""
    removed, updated = [], []
    for key in before.keys() | after.keys():
        if key in {"requests", "deliveries"}:
            old_items, new_items = before[key], after[key]
            for identity in old_items.keys() - new_items.keys():
                removed.append(_json_path(key, identity))
            for identity, value in new_items.items():
                if identity not in old_items or value != old_items[identity]:
                    updated.extend((_json_path(key, identity), _json(value)))
        elif key not in after:
            removed.append(_json_path(key))
        elif key not in before or before[key] != after[key]:
            updated.extend((_json_path(key), _json(after[key])))
    expression, parameters = "deliveries_json", []
    if removed:
        expression = f"JSON_REMOVE({expression},{','.join(['%s'] * len(removed))})"
        parameters.extend(removed)
    if updated:
        pairs = ",".join(["%s,JSON_EXTRACT(%s,'$')"] * (len(updated) // 2))
        expression = f"JSON_SET({expression},{pairs})"
        parameters.extend(updated)
    return expression, parameters


def _json(value: Any) -> str:
    """固定 JSON 编码，身份摘要不依赖 ASCII 转义或默认分隔空格。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _facts_document(summary: MemorySummary) -> dict[str, Any]:
    """保存摘要模型副本及可审计来源，不将压缩器声明当作独立证据。"""
    return {"schema_version": 1, "entries": list(summary.entries),
            "source_integrity": summary.source_integrity}


def _bounded_entries(entries: tuple[dict, ...], maximum: int) -> tuple[dict, ...]:
    """按明确事实优先级保留完整条目，超大原文不截成可能改变含义的伪事实。"""
    priority = {"correction": 0, "relationship": 1, "preference": 2, "agreement": 3,
                "task": 4, "fact": 5, "context": 6}
    selected: list[dict] = []
    used = 0
    for entry in sorted(entries, key=lambda item: (
        priority.get(item.get("kind"), 6), item.get("status") in {"completed", "cancelled"},
    )):
        size = len(_render_entry(entry)) + 1
        if size > maximum:
            entry = {**entry, "content": "[原文过长，未保留未经验证的部分正文]",
                     "status": "truncated"}
            size = len(_render_entry(entry)) + 1
        if used + size > maximum:
            continue
        selected.append(entry)
        used += size
    return tuple(selected)


def _render_entry(entry: dict) -> str:
    """同时渲染事实类别、任务状态和来源，已完成或取消的任务不能被复述为待办。"""
    status = "未验证历史上下文" if entry.get("status") in {
        "unverified", "truncated",
    } else "历史上下文"
    subject = entry.get("subject_id", "unknown")
    observed = entry.get("observed_at") or "未知时间"
    refs = ",".join(entry.get("source_event_refs", ())) or "未知来源"
    kind = entry.get("kind", "context")
    category = {
        "correction": "用户更正", "relationship": "人物关系", "preference": "明确偏好",
        "agreement": "约定", "task": "任务", "fact": "历史事实", "context": "对话背景",
    }.get(kind, "对话背景")
    details = category
    if kind == "task":
        task_state = {"open": "未完成", "completed": "已完成", "cancelled": "已取消"}.get(
            entry.get("status"), "未明确",
        )
        details = f"任务状态：{task_state}"
    return (
        f"[{status}；{details}；主体={subject}；时间={observed}；事件={refs}] {entry['content']}"
    )


def _render_memory(entries: tuple[dict, ...], maximum: int) -> str:
    """每次从受限结构化事实渲染，禁止绕过引用复核读取旧文本副本。"""
    return "\n".join(_render_entry(entry) for entry in _bounded_entries(entries, maximum))


def _validate_source(source: dict[str, str] | None) -> dict[str, str]:
    """来源只能由收消息入口传递，正文里的昵称和角色文本没有提升身份的能力。"""
    if source is None:
        return {}
    allowed = {"speaker_id", "scene", "source_kind", "bot_id", "group_id", "platform",
               "source_event_id", "source_text"}
    if not isinstance(source, dict) or source.keys() - allowed or any(
        not isinstance(value, str)
        or "\0" in value
        or (key != "source_text" and (not value or len(value) > 256))
        or (key == "source_text" and len(value) > 20_000)
        for key, value in source.items()
    ):
        raise ValueError("invalid received message source")
    if source.get("source_kind", "unknown") not in {"user", "assistant", "tool", "unknown"}:
        raise ValueError("invalid received message source kind")
    if source.get("scene", "unknown") not in {"private", "group", "unknown"}:
        raise ValueError("invalid received message scene")
    return dict(source)


def _digest(*values: Any) -> str:
    """以明确结构计算身份，避免字符串拼接的分隔符碰撞。"""
    return hashlib.sha256(_json(values).encode("utf-8")).hexdigest()


def _delivery_identity(
    session_id: str, generation_id: str, request_id: str | None,
    content: str, material_ids: tuple[str, ...],
) -> str:
    """平台确认号独立于正文身份，允许占位的空号随后替换为真实回执。"""
    return _digest(session_id, generation_id, request_id, content, material_ids)


def _check_delivery_identity(delivery: dict[str, Any], identity: str) -> None:
    """已使用的幂等身份不能代表另一请求、正文、素材或代际。"""
    if delivery["identity"] != identity:
        raise ValueError("sent message delivery identity conflicts")


def _compression_key(compression: MemoryCompression) -> str:
    """只绑定摘要来源，不将普通追加消息当作版本冲突。"""
    return _digest(
        compression.previous_memory, compression.previous_facts,
        [(turn.user, turn.assistant, turn.request_id) for turn in compression.turns],
        [(event.id, event.created_at, event.source) for event in compression.events],
    )


def _event_order(event: dict[str, Any]) -> tuple[str, int]:
    """UTC 时间是主序，序号仅仲裁同一微秒的消息。"""
    return event["created_at"], event["sequence"]


def _utc(value: datetime) -> datetime:
    """有时区时间转换为 UTC，无时区按数据库既有 UTC 契约解释。"""
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _validate_session(session_id: str) -> None:
    """会话标识沿用持久库长度，不能隐式截断产生跨会话冲突。"""
    if not isinstance(session_id, str) or not session_id or len(session_id) > 128:
        raise ValueError("invalid session context session")


def _validate_generation(generation_id: str) -> None:
    """只接受系统生成的完整 UUID 十六进制代际。"""
    if not isinstance(generation_id, str) or not re.fullmatch(r"[a-f0-9]{32}", generation_id):
        raise ValueError("invalid sent message generation")


def _validate_delivery_id(delivery_id: str) -> None:
    """投递键是网关计算的 SHA256，不能被任意短键替代。"""
    if not isinstance(delivery_id, str) or not re.fullmatch(r"[a-f0-9]{64}", delivery_id):
        raise ValueError("invalid sent message delivery id")


def _validate_message_id(message_id: str | None) -> None:
    """平台回执允许无 ID，但已有 ID 不得为空或无限增长。"""
    if message_id is not None and (
        not isinstance(message_id, str) or not message_id or len(message_id) > 128
    ):
        raise ValueError("invalid sent message platform id")


def _validate_content(content: str, *, allow_empty: bool = False) -> None:
    """与生成正文加素材引用的字符上限一致，不把中文或 emoji 当作字节拒绝。"""
    if not isinstance(content, str) or (not allow_empty and not content) \
            or len(content) > _MAX_CONTENT_CHARS:
        raise ValueError("invalid session context content")


def _validate_delivery(
    generation_id: str, delivery_id: str, request_id: str | None, message_id: str | None,
    content: str, material_ids: tuple[str, ...], *, allow_empty_content: bool = False,
) -> None:
    """复用请求校验，素材只保留有界标识，不能解释为路径或自动读取文件。"""
    if not isinstance(allow_empty_content, bool):
        raise ValueError("invalid sent message empty content flag")
    _validate_generation(generation_id)
    _validate_delivery_id(delivery_id)
    validate_request_id(request_id)
    _validate_message_id(message_id)
    _validate_content(content, allow_empty=allow_empty_content)
    if allow_empty_content and material_ids:
        raise ValueError("empty sent message cannot include materials")
    if not isinstance(material_ids, tuple) or len(material_ids) > 100 or any(
        not isinstance(value, str) or not value or len(value) > 128 for value in material_ids
    ):
        raise ValueError("invalid sent message materials")
