"""普通与 Agent 调用统一归档，保留来源身份并清理结构化上下文凭据。"""

import base64
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field

from agent_bot.agent.contracts import StepView
from agent_bot.ai.call_origin import (
    auto_speak_call,
    automatic_decision_action,
    autonomy_call,
    command_call,
    failure_parent_request,
)
from agent_bot.ai.contracts import AiModel, Page, TokenUsage
from agent_bot.ai.database import AiDatabase, page_limit, query, sql_columns
from agent_bot.ai.errors import AiError
from agent_bot.services.llm_timing import timing_snapshot

CallType = Literal["ordinary", "agent", "auto_speak", "unknown"]
CallCategory = Literal["conversation", "system", "memory"]
SystemKind = Literal["auto_speak", "command"]
SystemFilter = Literal["auto_speak", "command", "memory_log"]
_TABLE = "agent_bot_call_record"
_MEMORY_LOG_SOURCE = "python:agent_bot_memory_log"
_MEMORY_DECISIONS = (
    "memory_context", "memory_promotion", "summarize_memory", "apply_memory",
    "knowledge_admission", "person_profile",
)
_MEMORY_COMPRESSION = (
    "source='python:agent_bot_ai_session' AND SUBSTR(request_id,1,10)='qq-memory-' "
    "AND SUBSTR(session_Id,-7)=':memory'"
)
_RECORD_TIMEZONE = timezone(timedelta(hours=8))
_CALL_ORIGIN = (
    "COALESCE(JSON_EXTRACT(data,'$.call_origin'),"
    "JSON_EXTRACT(data,'$.original_data.call_origin'))"
)
_DECISION_ACTION = (
    "COALESCE(JSON_EXTRACT(data,'$.decision_action'),"
    "JSON_EXTRACT(data,'$.original_data.decision_action'))"
)
_MODEL_METADATA = f"""
JSON_OBJECT(
 'configured_model',COALESCE(JSON_EXTRACT(data,'$.configured_model'),
                            JSON_EXTRACT(data,'$.original_data.configured_model')),
 'primary_model',JSON_EXTRACT(request_context,'$.model_routes.primary'),
 'fallback_model',JSON_EXTRACT(request_context,'$.model_routes.fallback'),
 'call_origin',{_CALL_ORIGIN},
 'decision_action',{_DECISION_ACTION}
) AS model_metadata
"""
# 分类规则由数据库生成列维护，索引保存分类值，计数不再扫描历史大 JSON。
_SYSTEM_KIND = "system_kind"
_SECRET = re.compile(
    r"^(?:authorization|proxyauthorization|cookie|setcookie|password|passwd|secret|"
    r"apikey|accesskey|accesskeyid|accesskeysecret|credential|credentials|"
    r"token|accesstoken|refreshtoken|sessiontoken|toolsessiontoken|chattoken|"
    r"usercertificate|clientsecret|signature|signedurl|imageurls|videourls|encryptedcontent)$",
    re.I,
)


def sanitize_context(value: Any) -> Any:
    """递归清除凭据字段，工具参数中的 JSON 字符串也按结构清理。"""
    if isinstance(value, dict):
        return {
            k: sanitize_context(v)
            for k, v in value.items()
            if not _SECRET.fullmatch(re.sub(r"[^a-zA-Z]", "", k))
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_context(v) for v in value]
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                return json.dumps(sanitize_context(json.loads(value)), ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        return re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", value)
    return value


def json_value(value):
    """数据库 JSON 与导出 JSON 共享解析，不把非法 JSON 静默当作空值。"""
    return json.loads(value) if isinstance(value, str) else value


def bounded_record(record):
    """满足旧 TEXT/VARCHAR 上限，超长原文放入 data 扩展字段，不丢失正文。"""
    result = dict(record)
    overflow = {}
    for key in ("content", "replay_context"):
        value = result.get(key)
        if value is not None and len(value.encode("utf-8")) > 65535:
            overflow[key] = value
            result[key] = value.encode("utf-8")[:65535].decode("utf-8", errors="ignore")
    for key in ("session_Id", "request_id", "model"):
        value = result.get(key)
        if value is not None and len(value) > 255:
            overflow[key] = value
            result[key] = value[:255]
    if overflow:
        result["data"] = {"original_data": result.get("data"), "full_fields": overflow}
        if isinstance(record.get("data"), dict) and "system_kind" in record["data"]:
            result["data"]["system_kind"] = record["data"]["system_kind"]
    return result


def call_record_time(value: datetime | str) -> datetime:
    """将原始执行表的 UTC 时间转换为北京时间，与旧记录统一排序和显示。

    原始表继续保存 UTC；统一表的无时区时间约定为北京时间，精度固定到秒。
    显式使用 UTC+8，避免依赖部署机器或数据库会话的本地时区。
    """
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(_RECORD_TIMEZONE).replace(tzinfo=None, microsecond=0)


def source_record_time(value: datetime | str) -> datetime:
    """统一为无时区 UTC 并保留微秒，供普通执行接口和原始时间排序使用。"""
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).replace(tzinfo=None)


def python_record(row, type, context=None):
    """归档执行正文、脱敏上游响应、用量和来源，不创建知识审核任务。"""
    data = {
        key: json_value(row[key]) if key in {"usage", "revisions"} else row[key]
        for key in ("usage", "revisions", "configured_model", "backend", "entry", "error_code")
        if key in row
    }
    if row.get("llm_response") is not None:
        data["llm_response"] = row["llm_response"]
    is_decision = auto_speak_call.get()
    if action := automatic_decision_action.get():
        # 共用模型不代表共用业务分类；回复选择仍属于发言决策，不能混入任务筛选。
        reply_decision = action in {"auto_reply", "auto_speak"}
        if reply_decision:
            type = "auto_speak"
            data["decision_backend"] = "llm"
        data.update(system_kind="auto_speak" if reply_decision else "command",
                    call_origin="automatic_decision", decision_action=action)
    elif is_decision:
        # 单次群聊决策沿用普通调用归档，系统分类不混入普通对话分页。
        type = "auto_speak"
        data.update(system_kind="auto_speak", decision_backend="llm",
                    call_origin="auto_speak")
    elif autonomy_call.get():
        # 沿用已建索引的系统指令分类，额外来源标记区分后台循环与真人指令。
        data.update(system_kind="command", call_origin="autonomy")
    elif command_call.get():
        data["system_kind"] = "command"
    if parent := failure_parent_request.get():
        data.update(call_origin="failure_explanation", parent_request_id=parent)
    result = bounded_record(
        {
            "session_Id": row["session_id"],
            "content": row["prompt"],
            "replay_context": row["content"],
            "create_time": call_record_time(row["created_at"]),
            "duration": row["duration_ms"],
            "user_certificate": None,
            "model": row["model"],
            "data": data,
            "request_context": sanitize_context(context),
            "request_id": row["request_id"],
            "type": type,
            "source": "python:agent_bot_agent_run"
            if type == "agent"
            else "python:agent_bot_ai_session",
            "source_id": row["execution_id"],
            "execution_id": row["execution_id"],
            "status": row["status"],
            **({"created_at_utc": source_record_time(row["created_at"])}
               if type in {"ordinary", "auto_speak"} else {}),
        }
    )
    if row['status'] in {'completed', 'failed', 'cancelled'}:
        if timings := timing_snapshot(row['execution_id']):
            # 放在兼容包装之外，超长正文也能直接按请求 ID 读取诊断；不补写历史记录。
            result['data']['timings'] = timings
    return result


def decision_record(row):
    """以北京时间归档决策结果，保留原表 ID，不复制群聊状态或其他输入正文。"""
    result = {
        key: row[key] for key in
        ("mcp_code", "mcp_revision", "should_speak", "confidence", "error_code")
    }
    return bounded_record({
        "session_Id": row["session_id"], "request_id": row["request_id"],
        "content": None, "replay_context": json.dumps(result, ensure_ascii=False),
        "create_time": call_record_time(row["created_at"]), "duration": row["duration_ms"],
        "user_certificate": None, "model": None, "data": result, "request_context": None,
        "type": "auto_speak", "source": "python:agent_bot_auto_speak_decision",
        "source_id": row["id"], "execution_id": None, "status": row["status"],
    })


def legacy_record(row, source):
    """旧系统缺少类型时使用确定证据；无法识别的历史记录保留 unknown。"""
    data, context = json_value(row.get("data")), json_value(row.get("request_context"))
    d, c = data if isinstance(data, dict) else {}, context if isinstance(context, dict) else {}
    if d.get("type") == "auto_speak_decision" or ("state" in c and "shouldSpeak" in d):
        type = "auto_speak"
    elif "toolCalls" in d or c.get("agentId") or "maxSteps" in c:
        type = "agent"
    elif any(k in d for k in ("choices", "output", "stop_reason", "done")):
        type = "ordinary"
    else:
        type = "unknown"
    cert = row.get("user_certificate")
    # 兼容旧库可能保存明文的版本；已有常见摘要保持可关联，明文不可迁入。
    if cert and not re.fullmatch(r"(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{64})", cert):
        cert = "sha256:" + hashlib.sha256(cert.encode()).hexdigest()
    status = d.get("status")
    if status not in {"completed", "failed", "cancelled", "running"}:
        status = "completed" if row.get("replay_context") is not None else "unknown"
    return bounded_record(
        {
            **{
                k: row.get(k)
                for k in (
                    "content",
                    "replay_context",
                    "create_time",
                    "duration",
                    "model",
                    "request_id",
                )
            },
            "session_Id": row.get("session_Id", row.get("session_id")),
            "user_certificate": cert,
            "data": sanitize_context(data),
            "request_context": sanitize_context(context),
            "type": type,
            "source": source,
            "source_id": str(row["id"]),
            "execution_id": None,
            "status": status,
        }
    )


def insert_record(connection, values):
    """在调用者事务内写入统一记录；失败由调用者整体回滚。"""
    values = dict(values)
    for key in ("data", "request_context"):
        values[key] = (
            json.dumps(values[key], ensure_ascii=False, allow_nan=False)
            if values.get(key) is not None
            else None
        )
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {_TABLE} ({sql_columns(values)}) VALUES "
            f"({','.join(['%s'] * len(values))})",
            tuple(values.values()),
        )


class CallSummary(AiModel):
    """列表提供有界用量，不携带正文、凭据摘要或大 JSON。"""

    id: int
    session_Id: str | None
    create_time: datetime | None
    duration: int | None
    model: str | None
    provider_name: str | None = None
    request_id: str | None
    type: CallType
    system_kind: SystemKind | None = None
    call_origin: str | None = None
    decision_action: str | None = None
    source: str
    source_id: str
    execution_id: str | None
    status: str
    usage: TokenUsage = Field(default_factory=TokenUsage)


class CallDetail(CallSummary):
    """认证管理端查看完整请求、响应及来源身份。"""

    content: str | None
    replay_context: str | None
    user_certificate: str | None
    data: Any = None
    request_context: Any = None
    tool_steps: list[StepView] = Field(default_factory=list)
    model_steps: list[StepView] = Field(default_factory=list)
    related_records: list["CallDetail"] = Field(default_factory=list)


class CallStatistics(AiModel):
    """所选区间归档用量与失败率；缓存仅使用同时上报缓存和输入用量的调用。"""

    conversation_count: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    cached_tokens: int = Field(ge=0)
    cache_prompt_tokens: int = Field(ge=0)
    cache_hit_rate: float | None = Field(default=None, ge=0, le=1)
    model_call_count: int = Field(ge=0)
    failed_model_calls: int = Field(ge=0)
    model_failure_rate: float | None = Field(default=None, ge=0, le=1)


class CallCount(AiModel):
    """独立返回筛选后的条数，避免统计扫描阻塞首屏及每次翻页。"""

    total: int = Field(ge=0)


def _call_source_condition(call_source: str) -> tuple[str, tuple[str, ...]]:
    """区分原始归档、业务来源与决策动作；两个数据库的 JSON 字符串引号不同。"""
    kind, separator, value = call_source.partition(":")
    if separator and kind == "origin" and not value:
        return f"COALESCE({_CALL_ORIGIN},'') IN (%s,%s,%s)", ("", '""', "null")
    if not separator or not 1 <= len(value) <= 191:
        raise AiError("AI_INVALID_PAGE", status_code=422)
    if kind == "archive":
        return "source=%s", (value,)
    if kind == "memory" and value == "compression":
        return _MEMORY_COMPRESSION, ()
    encoded = json.dumps(value, ensure_ascii=False)
    if kind == "origin":
        return f"{_CALL_ORIGIN} IN (%s,%s)", (value, encoded)
    if kind == "decision":
        return (
            f"{_CALL_ORIGIN} IN (%s,%s) AND {_DECISION_ACTION} IN (%s,%s)",
            ("automatic_decision", '"automatic_decision"', value, encoded),
        )
    raise AiError("AI_INVALID_PAGE", status_code=422)


def _call_conditions(
    type: CallType | None, session_id: str | None, status: str | None,
    category: CallCategory | None, system_kind: SystemFilter | None, call_source: str | None,
) -> tuple[list[str | None], list[str], list[Any]]:
    """列表和计数共用分类及筛选校验，防止总页数与实际记录范围不一致。"""
    if type not in {None, "ordinary", "agent", "auto_speak", "unknown"}:
        raise AiError("AI_INVALID_PAGE", status_code=422)
    if category not in {None, "conversation", "system", "memory"} or system_kind not in {
        None, "auto_speak", "command", "memory_log",
    }:
        raise AiError("AI_INVALID_PAGE", status_code=422)
    filters = [type, session_id, status, category, system_kind]
    # 子调用仍独立保存用量，列表按原任务展示；关联详情不受此筛选限制。
    conditions = ["is_failure_explanation=0"]
    args = []
    for field, value in zip(("type", "session_Id", "status"), filters[:3], strict=True):
        if value is not None:
            conditions.append(f"`{field}`=%s")
            args.append(value)
    if category == "memory":
        actions = (*_MEMORY_DECISIONS, *(json.dumps(action) for action in _MEMORY_DECISIONS))
        placeholders = ",".join(["%s"] * len(actions))
        conditions.append(
            f"(source IN (%s,%s) OR ({_MEMORY_COMPRESSION}) OR ({_CALL_ORIGIN} IN (%s,%s) "
            f"AND {_DECISION_ACTION} IN ({placeholders})))"
        )
        args.extend((_MEMORY_LOG_SOURCE, "python:chat_memory_buffer",
                     "automatic_decision", '"automatic_decision"', *actions))
    elif category is not None:
        # SQLite 对虚拟列的 IS NOT NULL 可能全表扫描，列举两个确定分类以使用索引。
        conditions.append(
            f"{_SYSTEM_KIND} IN ('auto_speak','command')" if category == "system"
            else f"{_SYSTEM_KIND} IS NULL"
        )
    if system_kind == "memory_log":
        conditions.append("source=%s")
        args.append(_MEMORY_LOG_SOURCE)
    elif system_kind is not None:
        conditions.append(f"({_SYSTEM_KIND})=%s")
        args.append(system_kind)
    if call_source is not None:
        source_condition, values = _call_source_condition(call_source)
        filters.append(call_source)
        conditions.append(source_condition)
        args.extend(values)
    return filters, conditions, args


def _usage_number(*fields: str) -> str:
    """仅解析固定 JSON 数值路径，兼容历史协议及超长归档，不将空值视为零。"""
    paths = [f"$.{prefix}.{field}" for prefix in ("usage", "original_data.usage")
             for field in fields]
    parts = []
    for path in paths:
        value = f"JSON_EXTRACT(data, '{path}')"
        parts.append(
            f"CASE WHEN JSON_TYPE({value}) IN ('INTEGER','DOUBLE','integer','real') "
            f"THEN {value} END"
        )
    return "COALESCE(" + ",".join(parts) + ")" if len(parts) > 1 else parts[0]


def _usage_expressions() -> dict[str, str]:
    """列表、详情和累计统计共用协议映射；总量仅在输入输出均已知时补算。"""
    prompt = _usage_number("prompt_tokens", "input_tokens")
    completion = _usage_number("completion_tokens", "output_tokens")
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": f"COALESCE({_usage_number('total_tokens')},{prompt}+{completion})",
        "cached_tokens": _usage_number(
            "cached_tokens", "prompt_tokens_details.cached_tokens",
            "input_tokens_details.cached_tokens",
        ),
        "cache_prompt_tokens": f"COALESCE({_usage_number('cache_prompt_tokens')},{prompt})",
    }


def _usage_columns() -> str:
    """查询只返回五个用量数值，列表不为显示统计而加载整个归档 JSON。"""
    return ",".join(f"{value} AS usage_{field}"
                    for field, value in _usage_expressions().items())


def _usage_from_row(row: dict[str, Any]) -> TokenUsage:
    """将查询用量列收拢为契约；未上报缓存时不产生虚假的缓存输入分母。"""
    values = {field: row.pop(f"usage_{field}") for field in TokenUsage.model_fields}
    if values["cached_tokens"] is None:
        values["cache_prompt_tokens"] = None
    return TokenUsage.model_validate(values)


def _add_record_metadata(connection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """提取归档来源，按稳定引用还原旧记录的模型；无历史依据时不猜测。"""
    identities: list[tuple[dict[str, Any], list[str]]] = []
    references: set[str] = set()
    ids: set[int] = set()
    names: set[str] = set()
    for row in rows:
        metadata = json_value(row.pop("model_metadata")) or {}
        for field in ("call_origin", "decision_action"):
            value = metadata.get(field)
            row[field] = value if isinstance(value, str) else None
        routes = [
            value for value in (
                metadata.get("configured_model"), metadata.get("primary_model"),
                metadata.get("fallback_model"),
            )
            if isinstance(value, str) and value
        ]
        identities.append((row, routes))
        references.update(routes)
        if isinstance(row.get("model"), str):
            references.add(row["model"])
    for reference in references:
        match = re.fullmatch(r"model:([1-9][0-9]*)", reference)
        if match:
            ids.add(int(match.group(1)))
        else:
            names.add(reference)
    conditions, args = [], []
    if ids:
        conditions.append("m.id IN (" + ",".join("%s" for _ in ids) + ")")
        args.extend(ids)
    if names:
        placeholders = ",".join("%s" for _ in names)
        conditions.append(f"(m.alias IN ({placeholders}) OR m.upstream_model IN ({placeholders}))")
        args.extend(names)
        args.extend(names)
    models = query(
        connection,
        "SELECT m.id,m.alias,m.upstream_model,p.name AS provider_name "
        "FROM agent_bot_ai_model m JOIN agent_bot_ai_provider p ON p.id=m.provider_id WHERE "
        + " OR ".join(conditions),
        tuple(args),
    ) if conditions else []
    by_id = {f'model:{model["id"]}': model for model in models}
    for row, routes in identities:
        if isinstance(row["model"], str) and re.fullmatch(r"model:[1-9][0-9]*", row["model"]):
            # 旧失败记录只存了目录引用。仅用原 ID 查询，避免误用当前配置里的模型。
            model = by_id.get(row["model"])
            row["model"] = model["upstream_model"] if model is not None else None
            row["provider_name"] = model["provider_name"] if model is not None else None
            continue
        routed = []
        for reference in routes:
            routed.extend(model for model in models if reference in {
                f'model:{model["id"]}', model["alias"], model["upstream_model"],
            })
        matching = [model for model in routed if model["upstream_model"] == row.get("model")]
        candidates = matching or routed
        if not candidates and row.get("model"):
            candidates = [model for model in models if model["upstream_model"] == row["model"]]
        providers = {model["provider_name"] for model in candidates}
        row["provider_name"] = next(iter(providers)) if len(providers) == 1 else None
    return rows


def _memory_log_children(
    connection, row: dict[str, Any], projection: str,
) -> list[dict[str, Any]]:
    """只关联同会话可核实的直接模型子调用，不猜测重放的历史归属。"""
    data = row["data"]
    requests: dict[str, str] = {}
    classification_id = data.get("classification_request_id")
    if isinstance(classification_id, str) and classification_id:
        requests[classification_id] = "memory_context"
    topic_id = data.get("topic_id")
    if data.get("stage") == "tagged_admission" and type(topic_id) is int:
        requests[f"memory-buffer-topic-{topic_id}"] = "memory_promotion"
    if not requests:
        return []
    placeholders = ",".join("%s" for _ in requests)
    candidates = query(
        connection,
        f"SELECT {projection} FROM {_TABLE} WHERE session_Id=%s AND source=%s "
        f"AND request_id IN ({placeholders})",
        (row["session_Id"], "python:agent_bot_ai_session", *requests),
    )
    matches: dict[str, list[dict[str, Any]]] = {key: [] for key in requests}
    for child in candidates:
        request_id = child["request_id"]
        metadata = json_value(child["model_metadata"])
        if (
            request_id in requests and metadata["call_origin"] == "automatic_decision"
            and metadata["decision_action"] == requests[request_id]
        ):
            matches[request_id].append(child)
    children = {
        key: items[0] for key, items in matches.items()
        if len(items) == 1 and items[0]["id"] > row["id"]
    }
    if (
        isinstance(classification_id, str) and classification_id in children
        and classification_id != f"memory-context-{row['source_id']}"
    ):
        # 旧请求 ID 在重放中可能复用；只剩一份模型归档也不能反推归属。
        duplicate = query(
            connection,
            f"SELECT id FROM {_TABLE} WHERE session_Id=%s AND source=%s AND id<>%s "
            "AND JSON_EXTRACT(data,'$.classification_request_id')=JSON_EXTRACT(%s,'$') LIMIT 1",
            (row["session_Id"], _MEMORY_LOG_SOURCE, row["id"], json.dumps(classification_id)),
            one=True,
        )
        if duplicate is not None:
            del children[classification_id]
    return list(children.values())


class CallRecordStore(AiDatabase):
    """统一记录分页和幂等历史导入，时间相同时由自增主键稳定排序。"""

    async def start_memory_log(
        self, session_id: str, audit: dict[str, object],
    ) -> str:
        """单独记录每次入漏斗尝试，重放也保留独立结果。"""
        source_id = uuid4().hex
        await self.run(lambda connection: insert_record(connection, {
            "session_Id": session_id, "request_id": f"memory-log-{source_id}",
            "create_time": call_record_time(datetime.now(timezone.utc)),
            "type": "unknown", "source": _MEMORY_LOG_SOURCE, "source_id": source_id,
            "status": "running",
            "data": {"system_kind": "command", "call_origin": "memory_funnel", **audit},
        }), write=True)
        return source_id

    async def finish_memory_log(
        self, source_id: str, status: Literal["completed", "failed", "cancelled"],
        audit: dict[str, object],
    ) -> None:
        """更新当前处理结果，保留入口阶段写下的时间与来源。"""
        data = {"system_kind": "command", "call_origin": "memory_funnel", **audit}

        def write(connection):
            """仅结算本次运行中的漏斗日志。"""
            with connection.cursor() as cursor:
                cursor.execute(
                    f"UPDATE {_TABLE} SET status=%s,data=%s "
                    "WHERE source=%s AND source_id=%s AND status='running'",
                    (status, json.dumps(data, ensure_ascii=False), _MEMORY_LOG_SOURCE, source_id),
                )
                if cursor.rowcount != 1:
                    raise AiError("MEMORY_LOG_NOT_RUNNING", status_code=409)

        await self.run(write, write=True)

    async def statistics(
        self, *, start_time: datetime | None = None, end_time: datetime | None = None,
    ) -> CallStatistics:
        """按归档北京时间的左闭右开区间聚合，不重复累加原始执行表。

        失败率只计算明确成功或失败的调用；独立 MCP 决策不属于模型调用。
        不传区间的内部调用继续汇总完整归档，空分母保持未知。
        """
        conditions, args = ["source <> %s"], [_MEMORY_LOG_SOURCE]
        if start_time is not None:
            conditions.append("create_time >= %s")
            args.append(start_time)
        if end_time is not None:
            conditions.append("create_time < %s")
            args.append(end_time)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        usage = _usage_expressions()
        prompt, completion = usage["prompt_tokens"], usage["completion_tokens"]
        total, cached = usage["total_tokens"], usage["cached_tokens"]
        cache_prompt = usage["cache_prompt_tokens"]
        row = await self.run(lambda c: query(
            c,
            "SELECT COUNT(CASE WHEN system_kind IS NULL THEN 1 END) AS conversation_count, "
            "COUNT(CASE WHEN source <> 'python:agent_bot_auto_speak_decision' "
            "AND status IN ('completed','failed') THEN 1 END) AS model_call_count, "
            "COUNT(CASE WHEN source <> 'python:agent_bot_auto_speak_decision' "
            "AND status = 'failed' THEN 1 END) AS failed_model_calls, "
            "COALESCE(SUM(COALESCE(total_tokens,"
            "COALESCE(prompt_tokens,0)+COALESCE(completion_tokens,0))),0) "
            "AS total_tokens, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens, "
            "COALESCE(SUM(completion_tokens),0) AS completion_tokens, "
            "COALESCE(SUM(CASE WHEN cache_prompt_tokens IS NOT NULL THEN cached_tokens END),0) "
            "AS cached_tokens, "
            "COALESCE(SUM(CASE WHEN cached_tokens IS NOT NULL THEN cache_prompt_tokens END),0) "
            "AS cache_prompt_tokens "
            f"FROM (SELECT source, status, {_SYSTEM_KIND} AS system_kind, "
            f"{prompt} AS prompt_tokens, "
            f"{completion} AS completion_tokens, {total} AS total_tokens, "
            f"{cached} AS cached_tokens, {cache_prompt} AS cache_prompt_tokens "
            f"FROM {_TABLE}{where}) AS usage_records",
            tuple(args),
            one=True,
        ))
        row["cache_hit_rate"] = (
            row["cached_tokens"] / row["cache_prompt_tokens"]
            if row["cache_prompt_tokens"] else None
        )
        row["model_failure_rate"] = (
            row["failed_model_calls"] / row["model_call_count"]
            if row["model_call_count"] else None
        )
        return CallStatistics.model_validate(row)

    async def import_batch(self, rows):
        """单批原子导入，已存在的来源主键不会被历史快照覆盖。"""

        def write(connection):
            """唯一约束同时防止不同导入进程重复写入。"""
            pending = []
            known = set()
            for source in {row["source"] for row in rows}:
                ids = [row["source_id"] for row in rows if row["source"] == source]
                found = query(
                    connection,
                    f"SELECT source_id FROM {_TABLE} WHERE source=%s "
                    f"AND source_id IN ({','.join(['%s'] * len(ids))})",
                    (source, *ids),
                )
                known.update((source, row["source_id"]) for row in found)
            for row in rows:
                key = row["source"], row["source_id"]
                if key not in known:
                    pending.append(row)
                    known.add(key)
            if pending:
                columns = list(pending[0])
                params = []
                for row in pending:
                    for field in columns:
                        value = row[field]
                        if field in {"data", "request_context"} and value is not None:
                            value = json.dumps(value, ensure_ascii=False, allow_nan=False)
                        params.append(value)
                clause = "(" + ",".join(["%s"] * len(columns)) + ")"
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"INSERT INTO {_TABLE} ({sql_columns(columns)}) VALUES "
                        + ",".join([clause] * len(pending)),
                        tuple(params),
                    )
            return len(pending)

        return await self.run(write, write=True)

    async def record_failure(
        self, session_id: str, request_id: str, prompt: str, *, error_code: str,
        error_type: str, completed_tool_calls: int, request_context: dict,
    ) -> None:
        """保留原响应并注明宿主失败，准备阶段无模型记录时也建立独立失败归档。"""
        failure = {"error_code": error_code, "error_type": error_type,
                   "completed_tool_calls": completed_tool_calls, "stage": "conversation"}

        def write(connection):
            """原请求与失败说明分别归档，不覆盖原文、模型快照、工具步骤和用量。"""
            row = query(connection,
                f"SELECT * FROM {_TABLE} WHERE session_Id=%s AND request_id=%s "
                "ORDER BY id DESC LIMIT 1 FOR UPDATE", (session_id, request_id), one=True)
            if row is not None:
                data = json_value(row["data"]) or {}
                data["failure"] = failure
                data["error_code"] = error_code
                with connection.cursor() as cursor:
                    cursor.execute(f"UPDATE {_TABLE} SET status='failed',data=%s WHERE id=%s",
                                   (json.dumps(data, ensure_ascii=False), row["id"]))
                return
            insert_record(connection, bounded_record({
                "session_Id": session_id, "request_id": request_id, "content": prompt,
                "replay_context": "", "create_time": call_record_time(datetime.now(timezone.utc)),
                "duration": None, "model": None, "type": "agent", "status": "failed",
                "source": "python:agent_bot_qq_failure", "execution_id": None,
                "source_id": hashlib.sha256(f"{session_id}:{request_id}".encode()).hexdigest(),
                "user_certificate": None, "data": {"failure": failure, "error_code": error_code},
                "request_context": sanitize_context(request_context),
            }))

        await self.run(write, write=True)

    async def get_call(self, id: int, *, include_related: bool = True):
        """单次事务批量读取详情、关联调用与轮次步骤，仅按同会话请求身份关联。"""
        columns = sql_columns(set(CallDetail.model_fields) - {
            "tool_steps", "model_steps", "system_kind", "usage", "provider_name",
            "related_records", "call_origin", "decision_action",
        })

        def read(connection):
            """关联记录共用快照和目录查询，正文解析在线程内完成，避免阻塞事件循环。"""
            projection = (
                f"{columns}, {_SYSTEM_KIND} AS system_kind, {_usage_columns()}, {_MODEL_METADATA}"
            )
            row = query(
                connection,
                f"SELECT {projection} FROM {_TABLE} WHERE id=%s",
                (id,), one=True,
            )
            if row is None:
                raise AiError("AI_RECORD_NOT_FOUND", status_code=404)
            row["data"] = json_value(row["data"])
            peers = []
            if include_related and row["request_id"] and row["session_Id"]:
                data = row["data"] if isinstance(row["data"], dict) else {}
                if row["source"] == _MEMORY_LOG_SOURCE:
                    if data:
                        peers = _memory_log_children(connection, row, projection)
                else:
                    parent = data.get("parent_request_id") or row["request_id"]
                    peers = query(
                        connection,
                        f"SELECT {projection} FROM {_TABLE} WHERE session_Id=%s "
                        "AND request_id IN (%s,%s) AND id<>%s ORDER BY create_time,id",
                        (row["session_Id"], parent, f"{parent[:120]}-failure", id),
                    )
            rows = _add_record_metadata(connection, [row, *peers])
            executions = {
                item["execution_id"] for item in rows
                if item["source"] == "python:agent_bot_agent_run" and item["execution_id"]
            }
            round_steps: dict[str, list[StepView]] = {key: [] for key in executions}
            if executions:
                steps = query(
                    connection,
                    "SELECT * FROM agent_bot_agent_step WHERE execution_id IN ("
                    + ",".join("%s" for _ in executions)
                    + ") AND kind IN ('model_start','model_end','tool_start','tool_result') "
                    "ORDER BY execution_id,sequence",
                    tuple(executions),
                )
                for step in steps:
                    round_steps[step["execution_id"]].append(StepView.model_validate({
                        key: sanitize_context(json_value(value))
                        if key in {"arguments", "result"} else value
                        for key, value in step.items()
                    }))
            for item in rows:
                item["usage"] = _usage_from_row(item)
                for key in ("data", "request_context"):
                    item[key] = json_value(item[key])
                # 执行 ID 可能来自历史导入，只有 Agent 来源才能附带其工具步骤。
                steps = (
                    round_steps.get(item["execution_id"], [])
                    if item["source"] == "python:agent_bot_agent_run" else []
                )
                item["model_steps"] = [step for step in steps if step.kind.startswith("model_")]
                item["tool_steps"] = [step for step in steps if step.kind.startswith("tool_")]
            row["related_records"] = peers
            return CallDetail.model_validate(row)

        return await self.run(read)

    async def count_calls(
        self, *, type: CallType | None = None, session_id: str | None = None,
        status: str | None = None, category: CallCategory | None = None,
        system_kind: SystemFilter | None = None, call_source: str | None = None,
    ) -> CallCount:
        """复用列表条件精确计数，只按需解析来源，不缓存陈旧总数。"""
        _, conditions, args = _call_conditions(
            type, session_id, status, category, system_kind, call_source,
        )
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        row = await self.run(lambda c: query(
            c, f"SELECT COUNT(*) AS total FROM {_TABLE}{where}", tuple(args), one=True,
        ))
        return CallCount.model_validate(row)

    async def list_calls(
        self, *, type: CallType | None = None, session_id: str | None = None,
        status: str | None = None, limit: int = 10, cursor: str | None = None,
        category: CallCategory | None = None, system_kind: SystemFilter | None = None,
        page: int | None = None, call_source: str | None = None,
    ) -> Page[CallSummary]:
        """兼容游标与直接页码，先限定当前页主键，再提取用量，避免深页重复解析 JSON。"""
        page_limit(limit)
        if page is not None and (
            isinstance(page, bool) or not isinstance(page, int) or page < 1 or cursor is not None
        ):
            raise AiError("AI_INVALID_PAGE", status_code=422)
        filters, conditions, args = _call_conditions(
            type, session_id, status, category, system_kind, call_source,
        )
        if cursor:
            try:
                if len(cursor) > 2048:
                    raise ValueError
                obj = json.loads(base64.urlsafe_b64decode(cursor))
                if obj["filters"] != filters or type_of_id(obj["id"]) is False:
                    raise ValueError
                stamp = obj["time"]
                if stamp is None:
                    conditions.append("(create_time IS NULL AND id<%s)")
                    args.append(obj["id"])
                else:
                    stamp = datetime.fromisoformat(stamp)
                    conditions.append(
                        "(create_time<%s OR create_time IS NULL OR (create_time=%s AND id<%s))"
                    )
                    args.extend((stamp, stamp, obj["id"]))
            except (ValueError, KeyError, TypeError) as error:
                raise AiError("AI_INVALID_PAGE", status_code=422) from error
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        # LIMIT 阻止派生表合并，深页只扫描排序和筛选字段，用量只对选中的记录求值。
        source = (
            f"{_TABLE} JOIN (SELECT id AS record_id FROM {_TABLE}{where} "
            "ORDER BY create_time DESC,id DESC LIMIT %s OFFSET %s) AS selected "
            f"ON {_TABLE}.id=selected.record_id"
            if page is not None else f"{_TABLE}{where}"
        )
        paging = (limit + 1, (page - 1) * limit) if page is not None else (limit + 1,)
        def read(connection):
            """当前页记录与模型目录在同一快照解析，列表不加载完整 JSON。"""
            columns = sql_columns(
                set(CallSummary.model_fields)
                - {"system_kind", "usage", "provider_name", "call_origin", "decision_action"}
            )
            rows = query(
                connection,
                f"SELECT {columns}, {_SYSTEM_KIND} AS system_kind, {_usage_columns()}, "
                f"{_MODEL_METADATA} FROM {source} "
                "ORDER BY create_time DESC,id DESC" + ("" if page is not None else " LIMIT %s"),
                (*args, *paging),
            )
            return _add_record_metadata(connection, rows)

        rows = await self.run(read)
        items = []
        for row in rows[:limit]:
            row["usage"] = _usage_from_row(row)
            items.append(CallSummary.model_validate(row))
        after = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "id": items[-1].id,
                        "filters": filters,
                        "time": items[-1].create_time.isoformat()
                        if items[-1].create_time
                        else None,
                    }
                ).encode()
            ).decode()
            if len(rows) > limit
            else None
        )
        return Page[CallSummary](items=items, next_cursor=after)


def type_of_id(value):
    """严格区分布尔值与正整数游标。"""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0
