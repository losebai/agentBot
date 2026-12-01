"""为本地记忆漏斗保存有时限的话题、来源消息和实时内容。"""

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, TypeVar

import pymysql
from pydantic import BaseModel

from agent_bot.ai.call_records import json_value
from agent_bot.ai.database import AiDatabase, query
from agent_bot.database import database_connector
from agent_bot.database_pool import finish_database_write
from agent_bot.knowledge.errors import KnowledgeError
from agent_bot.memory.promotion import DEFAULT_PROMOTION_POLICY, PromotionPolicy, SelfReportSignal
from agent_bot.settings import DatabaseParams

BufferType = Literal["topic", "message", "ttl"]
T = TypeVar("T")

TOPIC_ADMISSION_PREFIX = "topic-admission:"

# 仅凭确切的首次写入回执退出临时范围；不删除原话或破坏事件去重。
_TEMPORARY_TOPIC = (
    "(t.promoted_at IS NULL OR NOT EXISTS (SELECT 1 FROM chat_memory_buffer b "
    "JOIN chat_memory_evidence e ON e.source_event_id=b.source_event_id "
    "AND e.source_kind='self_report' "
    "JOIN chat_tagged_memory m ON m.id=e.memory_id AND m.scope='user' "
    "JOIN chat_memory_operation o ON o.scope_id=m.scope_id AND o.request_id=b.source_event_id "
    "WHERE b.scope_id=t.scope_id AND b.topic_id=t.id AND b.buffer_type='message' "
    "AND o.operation_kind='save' "
    f"AND SUBSTR(o.operation_id,1,{len(TOPIC_ADMISSION_PREFIX)})='{TOPIC_ADMISSION_PREFIX}' "
    f"AND SUBSTR(o.operation_id,{len(TOPIC_ADMISSION_PREFIX) + 1})=CAST(t.id AS CHAR) "
    "AND JSON_EXTRACT(o.result_json,'$.status')=JSON_EXTRACT('\"saved\"','$') "
    "AND CAST(JSON_EXTRACT(o.result_json,'$.records[0].id') AS DECIMAL(20,0))=m.id))"
)


class BufferRecord(BaseModel):
    """统一数据库返回的时间类型；读取的时间均为数据库中的无时区 UTC。"""

    id: int
    scope_id: str
    buffer_type: BufferType
    topic_id: int | None
    source_event_id: str | None
    title: str | None
    content: str | None
    observed_at: datetime | None
    created_at: datetime
    expires_at: datetime
    promoted_at: datetime | None


class BufferTopic(BaseModel):
    """管理列表只返回话题元数据，不包含原话或内部作用域键。"""

    id: int
    title: str
    created_at: datetime
    expires_at: datetime
    promoted_at: datetime | None


class BufferStatistics(BaseModel):
    """当前有效的缓冲存量；达标话题不等于已归档。"""

    topic_count: int
    eligible_topic_count: int
    realtime_count: int


class BufferMessage(BaseModel):
    """详情展示同话题仍有效的原话及其可核对来源。"""

    source_event_id: str
    content: str
    observed_at: datetime


class BufferTopicDetail(BaseModel):
    """晋级时间与实际写入回执独立，未写入不会返回归档目标。"""

    topic: BufferTopic
    messages: list[BufferMessage]
    message_total: int
    memory_ids: list[int]
    knowledge_id: int | None
    knowledge_status: Literal["pending", "reviewing", "accepted", "rejected", "failed"] | None


class BufferInspection(AiDatabase):
    """使用业务连接池读取管理视图，不访问模型或刷新缓冲时限。"""

    async def statistics(self, *, now: datetime) -> BufferStatistics:
        """按同一时点聚合仍在临时范围内的话题和实时内容。"""
        stamp = _stamp(_utc(now))
        row = await self.run(lambda connection: query(
            connection,
            "SELECT COUNT(CASE WHEN buffer_type='topic' THEN 1 END) AS topic_count, "
            "COUNT(CASE WHEN buffer_type='topic' AND promoted_at IS NOT NULL THEN 1 END) "
            "AS eligible_topic_count, COUNT(CASE WHEN buffer_type='ttl' THEN 1 END) "
            "AS realtime_count FROM chat_memory_buffer t "
            f"WHERE buffer_type IN ('topic','ttl') AND expires_at>%s AND {_TEMPORARY_TOPIC}",
            (stamp,), one=True,
        ))
        return BufferStatistics.model_validate(row)

    async def topics(self, *, now: datetime, page: int, limit: int) -> dict:
        """排除过期和已经新增长期记忆的话题，再分页返回元数据。"""
        stamp = _stamp(_utc(now))

        def select(connection):
            """计数和列表使用相同条件与排序。"""
            active = ("FROM chat_memory_buffer t WHERE buffer_type='topic' AND expires_at>%s "
                      f"AND {_TEMPORARY_TOPIC}")
            total = query(connection, f"SELECT COUNT(*) AS total {active}", (stamp,), one=True)
            rows = query(connection,
                f"SELECT id,title,created_at,expires_at,promoted_at {active} "
                "ORDER BY expires_at DESC,id DESC LIMIT %s OFFSET %s",
                (stamp, limit, (page - 1) * limit))
            return {"items": rows, "total": total["total"]}

        return await self.run(select)

    async def topic(self, topic_id: int, *, now: datetime) -> BufferTopicDetail:
        """原话限最近 50 条；归档依据核对话题全部有效事件，不受展示上限影响。"""
        stamp = _stamp(_utc(now))

        def select(connection) -> BufferTopicDetail:
            """只在确定话题有效后读取证据和归档结果。"""
            topic = query(connection,
                "SELECT id,scope_id,title,created_at,expires_at,promoted_at "
                "FROM chat_memory_buffer WHERE id=%s AND buffer_type='topic' AND expires_at>%s",
                (topic_id, stamp), one=True)
            if topic is None:
                raise KnowledgeError("MEMORY_NOT_FOUND", status_code=404)
            args = (topic["scope_id"], topic_id, stamp)
            condition = ("b.scope_id=%s AND b.topic_id=%s "
                         "AND b.buffer_type='message' AND b.expires_at>%s")
            count = query(connection,
                f"SELECT COUNT(*) AS total FROM chat_memory_buffer b WHERE {condition}",
                args, one=True)
            messages = query(connection,
                "SELECT b.source_event_id,b.content,b.observed_at FROM chat_memory_buffer b "
                f"WHERE {condition} ORDER BY b.id DESC LIMIT 50", args)
            memory_ids: set[int] = set()
            review = None
            knowledge = None
            if topic["promoted_at"] is not None:
                receipts = query(connection,
                    "SELECT m.id,o.result_json "
                    "FROM chat_memory_buffer b JOIN chat_memory_evidence e "
                    "ON e.source_event_id=b.source_event_id AND e.source_kind='self_report' "
                    "JOIN chat_tagged_memory m ON m.id=e.memory_id AND m.is_deleted=0 "
                    "JOIN chat_memory_operation o ON o.scope_id=m.scope_id "
                    "AND o.request_id=b.source_event_id AND o.operation_id=%s "
                    f"AND o.operation_kind='save' WHERE {condition}",
                    (f"{TOPIC_ADMISSION_PREFIX}{topic_id}", *args))
                for row in receipts:
                    if any(ref["id"] == row["id"]
                           for ref in json_value(row["result_json"])["records"]):
                        memory_ids.add(row["id"])
                receipt = query(connection,
                    "SELECT JSON_EXTRACT(data,'$.knowledge_review') AS review "
                    "FROM agent_bot_call_record WHERE source='python:chat_memory_buffer' "
                    "AND source_id=%s AND request_id=%s",
                    (str(topic_id), f"knowledge-topic-{topic_id}"), one=True)
                if receipt is not None:
                    review = json_value(receipt["review"])
                    if review["status"] == "accepted":
                        knowledge = query(connection,
                            "SELECT id FROM chat_knowledge WHERE id=%s AND is_deleted=0",
                            (review["knowledge_id"],), one=True)
            return BufferTopicDetail(
                topic=BufferTopic.model_validate(topic),
                messages=[BufferMessage.model_validate(row) for row in messages],
                message_total=count["total"], memory_ids=sorted(memory_ids),
                knowledge_id=knowledge["id"] if knowledge is not None else None,
                knowledge_status=review["status"] if review is not None else None,
            )

        return await self.run(select)


@dataclass(frozen=True, slots=True)
class TopicEvidence:
    """晋级时锁内取得的同话题 QQ 来源，正文限于模型可核对的部分。"""

    event_id: str
    text: str
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class PromotedTopic:
    """话题首次达标时交给宿主的有界证据。"""

    id: int
    evidence: tuple[TopicEvidence, ...]


@dataclass(frozen=True, slots=True)
class BufferAppend:
    """消息写入结果；只有产生新资格的写入携带晋级证据。"""

    message_id: int
    topic_id: int
    promoted: PromotedTopic | None


def _utc(value: datetime) -> datetime:
    """输入必须携带时区，统一转为后端使用的 UTC。"""
    if value.utcoffset() is None:
        raise ValueError("缓冲时间必须携带时区")
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _stamp(value: datetime) -> str:
    """固定小数位，使 SQLite 文本比较与 MySQL 微秒时间比较一致。"""
    return value.isoformat(" ", timespec="microseconds")


def _source_time(observed_at: datetime, now: datetime, ttl: timedelta) -> datetime:
    """非未来且仍有效的来源才可被写入，旧事件重放不会获得新时限。"""
    observed = _utc(observed_at)
    if observed > now or observed + ttl <= now:
        raise ValueError("缓冲来源事件超出有效时间")
    return observed


def _check_scope(scope_id: str) -> None:
    """只接收宿主生成的规范作用域，避免两种后端截断或混淆范围。"""
    if len(scope_id) != 64 or any(char not in "0123456789abcdef" for char in scope_id):
        raise ValueError("无效的缓冲记忆作用域")


def _check_source(source_event_id: str, content: str) -> None:
    """来源键须符合列宽，且不能从空事件构造记忆。"""
    if (not source_event_id.strip() or source_event_id != source_event_id.strip()
            or len(source_event_id) > 200 or not content.strip()):
        raise ValueError("缓冲记忆需要有效的来源事件和正文")


def _check_limit(limit: int) -> None:
    """避免负数或无界查询，控制单次持锁和参数数量。"""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("缓冲批次数量须为 1 至 1000")


class MemoryBufferStore:
    """按宿主提供的作用域访问临时记忆，业务数据库由启动参数决定。"""

    def __init__(
        self, params: DatabaseParams, *, idle_ttl: timedelta = timedelta(hours=24),
        max_age: timedelta = timedelta(hours=72),
    ) -> None:
        """复用选定后端的连接适配，不在构造时访问数据库。"""
        if min(idle_ttl, max_age) <= timedelta(0):
            raise ValueError("话题保留期必须为正")
        self._connect = database_connector(params)
        self._idle_ttl = idle_ttl
        self._max_age = max_age

    async def _run(self, work: Callable[[Any], T], *, write: bool = False) -> T:
        """在线程内完成事务和连接释放，异常退出时关闭连接撤销未提交写入。"""
        def transaction() -> T:
            """读取不获取写锁；写操作在同一事务内锁定话题与关联数据。"""
            with closing(self._connect(
                cursorclass=pymysql.cursors.DictCursor, autocommit=not write,
                connect_timeout=5, read_timeout=10, write_timeout=10,
            )) as connection:
                if write:
                    connection.begin()
                with connection.cursor() as cursor:
                    result = work(cursor)
                if write:
                    connection.commit()
                return result

        return await finish_database_write(transaction)

    async def create_topic(self, scope_id: str, title: str, *, now: datetime) -> int:
        """新话题从创建时起生效，初始到期时间不超过总保留期。"""
        _check_scope(scope_id)
        created = _utc(now)
        return await self._run(
            lambda cursor: self._insert_topic(cursor, scope_id, title, created), write=True,
        )

    def _insert_topic(self, cursor: Any, scope_id: str, title: str, created: datetime) -> int:
        """新话题和首条消息可以共用同一事务，重复事件不能留下空话题。"""
        lifetime = min(self._idle_ttl, self._max_age)
        if not title.strip() or len(title) > 80:
            raise ValueError("无效的缓冲话题标题")
        cursor.execute(
            "INSERT INTO chat_memory_buffer (scope_id,buffer_type,title,created_at,expires_at) "
            "VALUES (%s,'topic',%s,%s,%s)",
            (scope_id, title, _stamp(created), _stamp(created + lifetime)),
        )
        return cursor.lastrowid

    async def append_message(
        self, scope_id: str, topic_id: int | None, source_event_id: str, content: str, *,
        observed_at: datetime, now: datetime, new_title: str | None = None,
        promotion_policy: PromotionPolicy = DEFAULT_PROMOTION_POLICY,
        self_report: SelfReportSignal | None = None,
    ) -> BufferAppend:
        """追加同范围来源，续期并在首次达标时记录晋级资格。"""
        _check_scope(scope_id)
        _check_source(source_event_id, content)
        if (topic_id is None) == (new_title is None):
            raise ValueError("须指定已有话题或新话题标题")
        created = _utc(now)
        observed = _source_time(observed_at, created, self._idle_ttl)

        def insert(cursor: Any) -> BufferAppend:
            """锁定话题直到写入和晋级判定结束；重复事件不能续期或晋级。"""
            if new_title is not None:
                parent_id = self._insert_topic(cursor, scope_id, new_title, created)
                cap = created + self._max_age
                previous_expiry = created + min(self._idle_ttl, self._max_age)
                promoted_at = None
            else:
                cursor.execute(
                    "SELECT t.* FROM chat_memory_buffer t WHERE t.scope_id=%s AND t.id=%s "
                    "AND t.buffer_type='topic' AND t.expires_at>%s "
                    f"AND {_TEMPORARY_TOPIC} FOR UPDATE",
                    (scope_id, topic_id, _stamp(created)),
                )
                row = cursor.fetchone()
                if row is None:
                    raise LookupError("缓冲话题不存在、已到期或已归档")
                topic = BufferRecord.model_validate(row)
                parent_id = topic.id
                cap = topic.created_at + self._max_age
                previous_expiry = topic.expires_at
                promoted_at = topic.promoted_at
                if cap <= created:
                    raise LookupError("缓冲话题已达到最大保留期")
            # 消息由话题统一续期，读取时同时核对话题到期和消息保留上限。
            cursor.execute(
                "INSERT INTO chat_memory_buffer (scope_id,buffer_type,topic_id,source_event_id,"
                "content,observed_at,created_at,expires_at) "
                "VALUES (%s,'message',%s,%s,%s,%s,%s,%s)",
                (scope_id, parent_id, source_event_id, content, _stamp(observed),
                 _stamp(created), _stamp(cap)),
            )
            message_id = cursor.lastrowid
            extended = min(observed + self._idle_ttl, cap)
            if extended > previous_expiry:
                cursor.execute("UPDATE chat_memory_buffer SET expires_at=%s WHERE id=%s",
                               (_stamp(extended), parent_id))
            if promoted_at is None:
                cursor.execute(
                    "SELECT source_event_id FROM chat_memory_buffer "
                    "WHERE scope_id=%s AND topic_id=%s AND buffer_type='message' AND expires_at>%s "
                    "ORDER BY id DESC LIMIT %s",
                    (scope_id, parent_id, _stamp(created), promotion_policy.min_messages),
                )
                events = tuple(row["source_event_id"] for row in cursor.fetchall())
                if promotion_policy.evaluate("topic", events, self_report=self_report) is not None:
                    cursor.execute("UPDATE chat_memory_buffer SET promoted_at=%s WHERE id=%s",
                                   (_stamp(created), parent_id))
                    cursor.execute(
                        "SELECT source_event_id,SUBSTR(content,1,600) AS content,observed_at "
                        "FROM chat_memory_buffer WHERE scope_id=%s AND topic_id=%s "
                        "AND buffer_type='message' AND expires_at>%s ORDER BY id DESC LIMIT 6",
                        (scope_id, parent_id, _stamp(created)),
                    )
                    evidence = tuple(TopicEvidence(
                        row["source_event_id"], row["content"],
                        datetime.fromisoformat(str(row["observed_at"])).replace(tzinfo=timezone.utc),
                    ) for row in cursor.fetchall())
                    return BufferAppend(message_id, parent_id, PromotedTopic(parent_id, evidence))
            return BufferAppend(message_id, parent_id, None)

        return await self._run(insert, write=True)

    async def contains_source(self, scope_id: str, source_event_id: str) -> bool:
        """已持久化的来源在队列恢复时不再分类，也不因重放刷新期限。"""
        _check_scope(scope_id)

        def select(cursor: Any) -> bool:
            """用唯一索引检查已处理事件，无需读取正文。"""
            cursor.execute(
                "SELECT id FROM chat_memory_buffer WHERE scope_id=%s AND source_event_id=%s",
                (scope_id, source_event_id),
            )
            return cursor.fetchone() is not None

        return await self._run(select)

    async def put_ttl(
        self, scope_id: str, source_event_id: str, content: str, *, observed_at: datetime,
        now: datetime, ttl: timedelta,
    ) -> int:
        """保存固定到期的实时内容，生命周期从来源事件起算。"""
        _check_scope(scope_id)
        _check_source(source_event_id, content)
        created = _utc(now)
        observed = _source_time(observed_at, created, ttl)

        def insert(cursor: Any) -> int:
            """实时行无话题关系，不参与话题续期或晋级。"""
            cursor.execute(
                "INSERT INTO chat_memory_buffer (scope_id,buffer_type,source_event_id,content,"
                "observed_at,created_at,expires_at) VALUES (%s,'ttl',%s,%s,%s,%s,%s)",
                (scope_id, source_event_id, content, _stamp(observed), _stamp(created),
                 _stamp(observed + ttl)),
            )
            return cursor.lastrowid

        return await self._run(insert, write=True)

    async def list_active(
        self, scope_id: str, buffer_type: BufferType, *, now: datetime, limit: int,
        topic_id: int | None = None,
    ) -> list[BufferRecord]:
        """只读本范围未到期、未归档的临时记录，读取不改变保留期。"""
        _check_scope(scope_id)
        _check_limit(limit)
        if buffer_type not in ("topic", "message", "ttl") or (
            (buffer_type == "message") != (topic_id is not None)
        ):
            raise ValueError("读取消息时须提供话题标识")
        stamp = _stamp(_utc(now))

        def select(cursor: Any) -> list[BufferRecord]:
            """按写入顺序倒序取有界结果；读取本身不改变到期时间。"""
            if buffer_type == "message":
                cursor.execute(
                    "SELECT b.* FROM chat_memory_buffer b JOIN chat_memory_buffer t "
                    "ON t.scope_id=b.scope_id AND t.id=b.topic_id AND t.buffer_type='topic' "
                    "WHERE b.scope_id=%s AND b.topic_id=%s AND b.buffer_type='message' "
                    f"AND b.expires_at>%s AND t.expires_at>%s AND {_TEMPORARY_TOPIC} "
                    "ORDER BY b.id DESC LIMIT %s",
                    (scope_id, topic_id, stamp, stamp, limit),
                )
            else:
                cursor.execute(
                    "SELECT t.* FROM chat_memory_buffer t WHERE t.scope_id=%s AND t.buffer_type=%s "
                    f"AND t.expires_at>%s AND {_TEMPORARY_TOPIC} ORDER BY t.id DESC LIMIT %s",
                    (scope_id, buffer_type, stamp, limit),
                )
            return [BufferRecord.model_validate(row) for row in cursor.fetchall()]

        return await self._run(select)

    async def recall_candidates(
        self, scope_id: str, source_event_id: str, *, observed_at: datetime, now: datetime,
    ) -> list[dict[str, Any]]:
        """读取最近的有效原话；不回传本轮事件或比本轮更新的消息。"""
        _check_scope(scope_id)
        stamp = _stamp(_utc(now))

        def select(cursor: Any) -> list[dict[str, Any]]:
            """已移入长期范围的消息不再作为临时原话注入回复。"""
            cursor.execute(
                "SELECT b.id,b.buffer_type,b.content,b.observed_at,t.title "
                "FROM chat_memory_buffer b LEFT JOIN chat_memory_buffer t "
                "ON t.scope_id=b.scope_id AND t.id=b.topic_id AND t.buffer_type='topic' "
                "WHERE b.scope_id=%s AND b.source_event_id<>%s AND b.observed_at<=%s "
                "AND b.expires_at>%s AND (b.buffer_type='ttl' OR "
                f"(b.buffer_type='message' AND t.expires_at>%s AND {_TEMPORARY_TOPIC})) "
                "ORDER BY b.observed_at DESC,b.id DESC LIMIT 64",
                (scope_id, source_event_id, _stamp(_utc(observed_at)), stamp, stamp),
            )
            return list(cursor.fetchall())

        return await self._run(select)

    async def purge_expired(self, *, now: datetime, limit: int) -> int:
        """每次处理至多 limit 个到期候选，过期话题及其消息一并清理。"""
        _check_limit(limit)
        stamp = _stamp(_utc(now))

        def purge(cursor: Any) -> int:
            """先移除过期话题的子记录，再移除所选过期记录，满足复合外键。"""
            cursor.execute(
                "SELECT id,scope_id,buffer_type FROM chat_memory_buffer WHERE expires_at<=%s "
                "ORDER BY expires_at,id LIMIT %s FOR UPDATE",
                (stamp, limit),
            )
            rows: list[Mapping[str, Any]] = cursor.fetchall()
            if not rows:
                return 0
            topics = [(row["scope_id"], row["id"]) for row in rows if row["buffer_type"] == "topic"]
            children = cursor.executemany(
                "DELETE FROM chat_memory_buffer WHERE scope_id=%s AND topic_id=%s", topics,
            ) if topics else 0
            placeholders = ",".join(["%s"] * len(rows))
            deleted = cursor.execute(
                f"DELETE FROM chat_memory_buffer WHERE id IN ({placeholders})",
                tuple(row["id"] for row in rows),
            )
            return children + deleted

        return await self._run(purge, write=True)
