"""启动前按显式清单升级所选业务库，不回放初始化或历史归档脚本。"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from importlib.metadata import distribution
from pathlib import Path
from typing import Any

import pymysql

from agent_bot import __version__
from agent_bot.database import database_connector
from agent_bot.settings import DatabaseParams, SettingsError
from agent_bot.sql_scripts import read_sql_file, split_sql

VERSION_TABLE = "agent_bot_schema_version"
HISTORY_TABLE = "agent_bot_schema_migration"
METADATA_TABLES = frozenset({VERSION_TABLE, HISTORY_TABLE})
MATERIAL_CLASSIFICATION_TABLES = frozenset({"chat_material_category", "chat_material_tag"})
BILIBILI_TABLES = frozenset({"agent_bot_bilibili_account", "agent_bot_bilibili_operation"})
STICKER_TABLES = frozenset({"agent_bot_sticker"})
EVOLUTION_TABLES = frozenset({
    "agent_bot_evolution_config", "agent_bot_evolution_profile", "agent_bot_evolution_event",
    "agent_bot_evolution_scope", "agent_bot_evolution_state", "agent_bot_evolution_record",
})
AUTONOMY_TABLES = frozenset({
    'agent_bot_autonomy_profile', 'agent_bot_autonomy_task', 'agent_bot_autonomy_episode',
    'agent_bot_autonomy_proposal', 'agent_bot_autonomy_audit',
})
PERSON_STATE_TABLES = frozenset({
    'agent_bot_person_profile', 'agent_bot_agent_mood', 'agent_bot_agent_mood_event',
})
AUTONOMY_INDEXES = {
    'agent_bot_autonomy_profile': (
        (('namespace', 'owner_key'), True), (('namespace', 'next_wake_at', 'id'), False),
    ),
    'agent_bot_autonomy_task': (
        (('profile_id', 'request_id'), True), (('profile_id', 'status', 'next_run_at'), False),
    ),
    'agent_bot_autonomy_episode': (
        (('profile_id', 'event_id'), True), (('profile_id', 'expires_at'), False),
    ),
    'agent_bot_autonomy_proposal': ((('profile_id', 'status', 'created_at'), False),),
    'agent_bot_autonomy_audit': ((('profile_id', 'created_at', 'id'), False),),
}


class UpgradeError(SettingsError):
    """正文只含固定操作提示和受控迁移 ID，不回显数据库异常或业务值。"""


@dataclass(frozen=True)
class Migration:
    """只允许发布者明确登记的有序增量，重入能力须单独声明。"""

    version: str
    name: str
    mysql: str
    sqlite: str
    reentrant: bool = False


MIGRATIONS = (
    Migration("0.5.7", "bilibili-v1", "mysql/v0.5.7.sql#bilibili-init",
              "sqlite/v0.5.7.sql#bilibili-init", True),
    Migration("0.5.9", "comfy-plugin-v1", "mysql/v0.5.9.sql#comfy-plugin",
              "sqlite/v0.5.9.sql#comfy-plugin", True),
    Migration("0.5.9", "material-classification-v1", "mysql/v0.5.9.sql#material-classification",
              "sqlite/v0.5.9.sql#material-classification", True),
    Migration("0.5.10", "agent-personality-v1", "mysql/v0.5.10.sql#agent-personality",
              "sqlite/v0.5.10.sql#agent-personality", True),
    Migration("0.5.10", "stickers-v1", "mysql/v0.5.10.sql#stickers-init",
              "sqlite/v0.5.10.sql#stickers-init", True),
    Migration("0.6.0", "agent-evolution-v1", "mysql/v0.6.0.sql#agent-evolution",
              "sqlite/v0.6.0.sql#agent-evolution", True),
    Migration("0.6.0", "evolution-independent-v2", "mysql/v0.6.0.sql#evolution-independent",
              "sqlite/v0.6.0.sql#evolution-independent", True),
    Migration("0.6.2", "provider-user-agent-v1", "mysql/v0.6.2.sql#provider-user-agent",
              "sqlite/v0.6.2.sql#provider-user-agent", True),
    Migration("0.6.2", "job-recovery-v1", "mysql/v0.6.2.sql#job-recovery",
              "sqlite/v0.6.2.sql#job-recovery", True),
    Migration("0.6.2", "call-record-classification-v1",
              "mysql/v0.6.2.sql#call-record-classification",
              "sqlite/v0.6.2.sql#call-record-classification", True),
    Migration('0.6.3', 'persistent-agent-v1', 'mysql/v0.6.3.sql#persistent-agent',
              'sqlite/v0.6.3.sql#persistent-agent', True),
    Migration('0.6.3', 'agent-portrait-v1', 'mysql/v0.6.3.sql#agent-portrait',
              'sqlite/v0.6.3.sql#agent-portrait', True),
    Migration('0.6.3', 'job-agent-execution-v1', 'mysql/v0.6.3.sql#job-agent-execution',
              'sqlite/v0.6.3.sql#job-agent-execution', True),
    Migration('0.6.3', 'call-record-read-indexes-v1', 'mysql/v0.6.3.sql#call-record-read-indexes',
              'sqlite/v0.6.3.sql#call-record-read-indexes', True),
    Migration('0.6.3', 'job-recurring-v1', 'mysql/v0.6.3.sql#job-recurring',
              'sqlite/v0.6.3.sql#job-recurring', True),
    Migration('0.6.4', 'knowledge-review-index-v1', 'mysql/v0.6.4.sql#knowledge-review-index',
              'sqlite/v0.6.4.sql#knowledge-review-index', True),
    Migration('0.6.5', 'mcp-usage-prompt-v1', 'mysql/v0.6.5.sql#mcp-usage-prompt',
              'sqlite/v0.6.5.sql#mcp-usage-prompt', True),
    Migration("0.6.7", "agent-media-models-v1", "mysql/v0.6.7.sql#agent-media-models",
              "sqlite/v0.6.7.sql#agent-media-models", True),
    Migration("0.7.1", "memory-buffer-v1", "mysql/v0.7.1.sql#memory-buffer-v1",
              "sqlite/v0.7.1.sql#memory-buffer-v1", True),
    Migration("0.7.1.2", "person-profile-mood-v1", "mysql/v0.7.1.2.sql#person-profile-mood-v1",
              "sqlite/v0.7.1.2.sql#person-profile-mood-v1", True),
    Migration("0.7.3", "agent-mood-recovery-v1", "mysql/v0.7.3.sql#agent-mood-recovery-v1",
              "sqlite/v0.7.3.sql#agent-mood-recovery-v1", False),
    Migration("0.7.3", "auto-speak-call-origin-v1",
              "mysql/v0.7.3.sql#auto-speak-call-origin-v1",
              "sqlite/v0.7.3.sql#auto-speak-call-origin-v1", True),
)


@dataclass(frozen=True)
class RetiredMigration:
    """已移出主程序的历史增量只核对完成凭证，不能在新库执行或恢复中断。"""

    version: str
    mysql_checksum: str
    sqlite_checksum: str


# 校验和来自拆分前的原始发布脚本；仅保留历史凭证，不依赖独立租户仓库。
RETIRED_MIGRATIONS = {
    "tenant-management-v1": RetiredMigration(
        "0.6.3",
        "6b8d84a0aaf454c50c521dc57957d47de1f08e27b52a71e6a0892e14d5e2fc90",
        "5b44b134bf271ff61308de9c77b171bc3e79ca8460b4fa025fdf068757232e97",
    ),
}


@dataclass(frozen=True)
class UpgradeResult:
    """向启动入口报告版本及本次实际完成的迁移，不包含连接凭据。"""

    previous_version: str | None
    current_version: str
    applied: tuple[str, ...]


def read_sql_resource(name: str) -> str:
    """只读取当前安装包的版本片段，缺文件或片段时不回退其他资源。"""
    return read_sql_file(distribution("taobot").locate_file("agent_bot/resources/" + name))


def _version(value: str) -> tuple[int, ...]:
    """按数值比较三段或四段稳定版本，缺省修订段按零比较。"""
    if not isinstance(value, str) or not re.fullmatch(
        r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:\.(0|[1-9]\d*))?", value
    ):
        raise UpgradeError("数据库版本标记无效，停止启动以避免错误升级。")
    parts = tuple(map(int, value.split(".")))
    return parts if len(parts) == 4 else (*parts, 0)


def _validate_retired_history(
    history: dict[str, dict[str, Any]],
    active: Sequence[Migration],
    backend: str,
    target_key: tuple[int, ...],
) -> None:
    """只接受明确登记且完整匹配的已完成历史迁移，未知来源仍阻止启动。"""
    for name in history.keys() - {item.name for item in active}:
        retired = RETIRED_MIGRATIONS.get(name)
        if retired is None or _version(retired.version) > target_key:
            raise UpgradeError(
                "数据库含当前程序未登记的迁移，请使用匹配版本，禁止猜测升级。"
            )
        row = history[name]
        checksum = retired.sqlite_checksum if backend == "sqlite" else retired.mysql_checksum
        if row["target_version"] != retired.version or row["checksum"] != checksum:
            raise UpgradeError(
                f"历史迁移校验和或版本不匹配：{name}；请使用匹配版本核对，禁止改写流水。"
            )
        if row["status"] != "applied":
            raise UpgradeError(
                f"历史迁移尚未完成：{name}；请使用原版本修复或恢复备份后再启动。"
            )


def _schema(connection: Any, backend: str) -> dict[str, set[str]]:
    """读取实际表列，未登记版本的数据库必须先核对已知升级起点。"""
    with connection.cursor() as cursor:
        if backend == "mysql":
            cursor.execute(
                "SELECT TABLE_NAME AS table_name,COLUMN_NAME AS column_name "
                "FROM information_schema.columns WHERE TABLE_SCHEMA=DATABASE()"
            )
            result: dict[str, set[str]] = {}
            for row in cursor.fetchall():
                result.setdefault(row["table_name"], set()).add(row["column_name"])
            return result
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        names = [row["name"] for row in cursor.fetchall()]
        result = {}
        for name in names:
            quoted = name.replace('"', '""')
            cursor.execute(f'PRAGMA table_xinfo("{quoted}")')
            result[name] = {row["name"] for row in cursor.fetchall()}
        return result


def _expected(script: str) -> dict[str, set[str]]:
    """在内存 SQLite 解析完整初始化结构，两种后端共享相同业务列名。"""
    with sqlite3.connect(":memory:") as connection:
        connection.executescript(script)
        names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        return {
            name: {row[1] for row in connection.execute(f'PRAGMA table_xinfo("{name}")')}
            for name in names
        }


def _validate(
    actual: dict[str, set[str]],
    expected: dict[str, set[str]],
    *,
    exclude: frozenset[str] = frozenset(),
) -> None:
    """允许历史兼容列和业务附加表，不把缺少旧数据迁移的库伪装为当前版本。"""
    missing = [
        name
        for name, columns in expected.items()
        if name not in exclude and not columns <= actual.get(name, set())
    ]
    if missing:
        raise UpgradeError(
            "数据库缺少必要的旧版升级结构，请先完成历史数据迁移；缺表或字段："
            + "、".join(sorted(missing)[:5])
        )


def _validate_model_baseline(connection: Any, backend: str) -> None:
    """0.5.5 模型身份升级改变唯一键，不能仅凭同名列接受未转换的旧库。"""
    with connection.cursor() as cursor:
        if backend == "sqlite":
            cursor.execute("PRAGMA index_list(agent_bot_ai_model)")
            rows = cursor.fetchall()
            valid = any(
                row["name"] == "uq_model_provider_upstream" and row["unique"] for row in rows
            )
            cursor.execute('PRAGMA index_info("uq_model_provider_upstream")')
            columns = tuple(
                row["name"] for row in sorted(cursor.fetchall(), key=lambda row: row["seqno"])
            )
        else:
            cursor.execute(
                "SHOW INDEX FROM agent_bot_ai_model WHERE Key_name='uq_model_provider_upstream'"
            )
            rows = cursor.fetchall()
            valid = bool(rows) and all(row["Non_unique"] == 0 for row in rows)
            columns = tuple(
                row["Column_name"] for row in sorted(rows, key=lambda row: row["Seq_in_index"])
            )
        if not valid or columns != ("provider_id", "upstream_model"):
            raise UpgradeError("数据库尚未完成旧版模型身份升级，请先执行对应历史数据迁移。")


def _validate_autonomy(connection: Any, backend: str) -> None:
    """持续执行依赖唯一键和外键仲裁，不能把只有同名列的残缺表登记为升级成功。"""
    with connection.cursor() as cursor:
        for table, required in AUTONOMY_INDEXES.items():
            indexes: set[tuple[tuple[str, ...], bool]] = set()
            if backend == 'sqlite':
                cursor.execute(f'PRAGMA index_list("{table}")')
                listed = cursor.fetchall()
                for index in listed:
                    name = index['name'].replace('"', '""')
                    cursor.execute(f'PRAGMA index_info("{name}")')
                    columns = tuple(row['name'] for row in sorted(
                        cursor.fetchall(), key=lambda row: row['seqno']))
                    if not index['partial']:
                        indexes.add((columns, bool(index['unique'])))
                cursor.execute(f'PRAGMA foreign_key_list("{table}")')
                foreign_keys = {(row['from'], row['table'], row['to'])
                                for row in cursor.fetchall()}
            else:
                cursor.execute(
                    'SELECT INDEX_NAME AS index_name,NON_UNIQUE AS non_unique,'
                    'SEQ_IN_INDEX AS position,COLUMN_NAME AS column_name,SUB_PART AS sub_part '
                    'FROM information_schema.statistics '
                    'WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s', (table,))
                grouped: dict[str, list[dict]] = {}
                for row in cursor.fetchall():
                    grouped.setdefault(row['index_name'], []).append(row)
                for rows in grouped.values():
                    if all(row['sub_part'] is None for row in rows):
                        indexes.add((tuple(row['column_name'] for row in sorted(
                            rows, key=lambda row: row['position'])), not rows[0]['non_unique']))
                cursor.execute(
                    'SELECT COLUMN_NAME AS column_name,REFERENCED_TABLE_NAME AS referenced_table,'
                    'REFERENCED_COLUMN_NAME AS referenced_column FROM information_schema.'
                    'key_column_usage WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s '
                    'AND REFERENCED_TABLE_NAME IS NOT NULL', (table,))
                foreign_keys = {
                    (row['column_name'], row['referenced_table'], row['referenced_column'])
                    for row in cursor.fetchall()
                }
            expected_foreign = set()
            if table != 'agent_bot_autonomy_profile':
                expected_foreign.add(('profile_id', 'agent_bot_autonomy_profile', 'id'))
            if table == 'agent_bot_autonomy_proposal':
                expected_foreign.add(('episode_id', 'agent_bot_autonomy_episode', 'id'))
            if not set(required) <= indexes or not expected_foreign <= foreign_keys:
                raise UpgradeError(f'持续智能体索引或外键结构不匹配：{table}，停止启动。')


def _validate_portrait(connection: Any, backend: str) -> None:
    """人物图必须有唯一归属与级联删除，避免残缺同名表留下重复图或孤立图。"""
    with connection.cursor() as cursor:
        if backend == "sqlite":
            cursor.execute("PRAGMA table_info(agent_bot_agent_portrait)")
            columns = {row["name"]: row for row in cursor.fetchall()}
            valid = (columns.get("agent_id", {}).get("pk") == 1
                     and columns.get("agent_id", {}).get("type", "").upper() == "INTEGER"
                     and all(columns.get(key, {}).get("notnull") for key in
                             ("mime_type", "image_data", "sha256", "updated_at"))
                     and columns.get("image_data", {}).get("type", "").upper() == "BLOB")
            cursor.execute("PRAGMA foreign_key_list(agent_bot_agent_portrait)")
            foreign = any(row["from"] == "agent_id" and row["table"] == "agent_bot_agent"
                          and row["to"] == "id" and row["on_delete"] == "CASCADE"
                          for row in cursor.fetchall())
        else:
            cursor.execute(
                "SELECT COLUMN_NAME AS name,DATA_TYPE AS type,COLUMN_KEY AS key_type,"
                "IS_NULLABLE AS nullable FROM information_schema.columns "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_agent_portrait'")
            columns = {row["name"]: row for row in cursor.fetchall()}
            valid = (columns.get("agent_id", {}).get("key_type") == "PRI"
                     and columns.get("image_data", {}).get("type") == "mediumblob"
                     and all(row["nullable"] == "NO" for row in columns.values()))
            cursor.execute(
                "SELECT k.COLUMN_NAME AS source,k.REFERENCED_TABLE_NAME AS target,"
                "k.REFERENCED_COLUMN_NAME AS target_column,r.DELETE_RULE AS delete_rule "
                "FROM information_schema.key_column_usage k JOIN information_schema."
                "referential_constraints r ON k.CONSTRAINT_SCHEMA=r.CONSTRAINT_SCHEMA "
                "AND k.CONSTRAINT_NAME=r.CONSTRAINT_NAME AND k.TABLE_NAME=r.TABLE_NAME "
                "WHERE k.TABLE_SCHEMA=DATABASE() AND k.TABLE_NAME='agent_bot_agent_portrait'")
            foreign = any(row["source"] == "agent_id" and row["target"] == "agent_bot_agent"
                          and row["target_column"] == "id" and row["delete_rule"] == "CASCADE"
                          for row in cursor.fetchall())
        if not valid or not foreign:
            raise UpgradeError("角色人物图主键、二进制列或级联外键结构不匹配，停止启动。")


def _validate_job_execution(connection: Any, backend: str) -> None:
    """重入不能把错误的同名字段登记成功；启动时持续核对新增列类型和空值语义。"""
    with connection.cursor() as cursor:
        if backend == "sqlite":
            cursor.execute("PRAGMA table_info(agent_bot_job)")
            columns = {row["name"]: (row["type"].lower(), bool(row["notnull"]),
                                     row["dflt_value"]) for row in cursor.fetchall()}
            expected = {"agent_code": ("text", False, None),
                        "execution_context": ("text", False, None)}
            cursor.execute("SELECT sql FROM sqlite_master WHERE name='agent_bot_job'")
            definition = re.sub(r"\s+", "", cursor.fetchone()["sql"]).lower()
            valid_json = ("check(execution_contextisnullorjson_valid(execution_context))"
                          in definition)
        else:
            cursor.execute(
                "SELECT COLUMN_NAME AS name,COLUMN_TYPE AS type,IS_NULLABLE AS nullable,"
                "COLUMN_DEFAULT AS default_value FROM information_schema.columns "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_job'")
            columns = {row["name"]: (row["type"].lower(), row["nullable"] == "NO",
                                     row["default_value"]) for row in cursor.fetchall()}
            expected = {"agent_code": ("varchar(64)", False, None),
                        "execution_context": ("json", False, None)}
            valid_json = True
        if not valid_json or any(columns.get(name) != value for name, value in expected.items()):
            raise UpgradeError("Job Agent 执行字段结构不匹配，停止启动；请核对定时执行增量。")


def _execute(connection: Any, script: str) -> None:
    """逐条执行受控脚本，不能使用会隐式提交 SQLite 事务的 executescript。"""
    with connection.cursor() as cursor:
        for statement in split_sql(script):
            cursor.execute(statement)


def _ensure_job_recurring(connection: Any, backend: str, script: str | None = None) -> None:
    """逐列恢复周期增量并核验唯一索引，避免 MySQL 中断后重复 ADD 或遗漏约束。"""
    statements = split_sql(script) if script is not None else []
    with connection.cursor() as cursor:
        for statement in statements[:-1]:
            column = re.search(r"ADD COLUMN (\w+)", statement)[1]
            if column not in _schema(connection, backend).get('agent_bot_job', set()):
                cursor.execute(statement)
        if backend == 'sqlite':
            cursor.execute('PRAGMA table_info(agent_bot_job)')
            columns = {row['name']: (row['type'].lower(), bool(row['notnull']),
                                    row['dflt_value']) for row in cursor.fetchall()}
            expected = {'schedule_id': ('text', False, None),
                        'repeat_interval_seconds': ('integer', False, None),
                        'repeat_enabled': ('integer', True, '0')}
            cursor.execute('PRAGMA index_list(agent_bot_job)')
            index = next((row for row in cursor.fetchall()
                          if row['name'] == 'uk_job_schedule_run'), None)
            cursor.execute('PRAGMA index_info(uk_job_schedule_run)')
            indexed = tuple(row['name'] for row in sorted(
                cursor.fetchall(), key=lambda row: row['seqno']))
            valid = index and index['unique'] and not index['partial']
        else:
            cursor.execute(
                "SELECT COLUMN_NAME AS name,COLUMN_TYPE AS type,IS_NULLABLE AS nullable,"
                "COLUMN_DEFAULT AS default_value FROM information_schema.columns "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_job'")
            columns = {row['name']: (
                re.sub(r'\b(int|tinyint)\(\d+\)', r'\1', row['type'].lower()),
                row['nullable'] == 'NO',
                str(row['default_value']) if row['default_value'] is not None else None,
            ) for row in cursor.fetchall()}
            expected = {'schedule_id': ('char(32)', False, None),
                        'repeat_interval_seconds': ('int unsigned', False, None),
                        'repeat_enabled': ('tinyint', True, '0')}
            cursor.execute(
                "SELECT INDEX_NAME AS index_name,NON_UNIQUE AS non_unique,"
                "SEQ_IN_INDEX AS position,COLUMN_NAME AS column_name,SUB_PART AS sub_part "
                "FROM information_schema.statistics "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s", ('agent_bot_job',))
            rows = [row for row in cursor.fetchall() if row['index_name'] == 'uk_job_schedule_run']
            indexed = tuple(row['column_name'] for row in sorted(
                rows, key=lambda row: row['position']))
            valid = rows and all(not row['non_unique'] and row['sub_part'] is None for row in rows)
        if any(columns.get(name) != value for name, value in expected.items()):
            raise UpgradeError('Job 周期字段结构不匹配，停止启动；请核对周期增量。')
        if not indexed and statements:
            cursor.execute(statements[-1])
        elif not valid or indexed != ('schedule_id', 'run_at'):
            raise UpgradeError('Job 周期唯一索引结构不匹配，停止启动；请核对周期增量。')


def _personality_column(connection: Any, backend: str) -> tuple[str, bool, Any] | None:
    """读取人格列的类型、非空性和默认值，区分完整新库与已提交的中间状态。"""
    with connection.cursor() as cursor:
        if backend == "mysql":
            cursor.execute(
                "SELECT DATA_TYPE AS data_type,IS_NULLABLE AS is_nullable,"
                "COLUMN_DEFAULT AS column_default FROM information_schema.columns "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_agent' "
                "AND COLUMN_NAME='personality_prompt'"
            )
            row = cursor.fetchone()
            if row:
                return row["data_type"], row["is_nullable"] == "NO", row["column_default"]
            return None
        cursor.execute("PRAGMA table_info(agent_bot_agent)")
        for row in cursor.fetchall():
            if row["name"] == "personality_prompt":
                return row["type"].lower(), bool(row["notnull"]), row["dflt_value"]
    return None


def _validate_personality(connection: Any, backend: str) -> None:
    """同名列仍须符合当前后端完整初始化结构，禁止将未知结构登记为迁移完成。"""
    expected = ("mediumtext", True, None) if backend == "mysql" else ("text", True, "''")
    if _personality_column(connection, backend) != expected:
        raise UpgradeError("Agent 人格字段结构不匹配，停止启动；请核对人格增量及完整初始化结构。")


def _upgrade_agent_media_models(connection: Any, backend: str, script: str) -> None:
    """逐列完成媒体模型增量并核对类型与外键，MySQL 已提交的列不重复添加。"""
    for statement in split_sql(script):
        column = re.search(r"ADD COLUMN (\w+)", statement)[1]
        if column not in _schema(connection, backend).get("agent_bot_agent", set()):
            with connection.cursor() as cursor:
                cursor.execute(statement)
    for column in ("image_model_id", "audio_model_id"):
        with connection.cursor() as cursor:
            if backend == "sqlite":
                cursor.execute("PRAGMA table_info(agent_bot_agent)")
                value = next((row for row in cursor.fetchall() if row["name"] == column), None)
                valid = (value is not None and value["type"].lower() == "integer"
                         and not value["notnull"] and value["dflt_value"] in (None, "NULL"))
                cursor.execute("PRAGMA foreign_key_list(agent_bot_agent)")
                foreign = any(row["from"] == column and row["table"] == "agent_bot_ai_model"
                              and row["to"] == "id" for row in cursor.fetchall())
            else:
                cursor.execute(
                    "SELECT COLUMN_TYPE AS column_type,IS_NULLABLE AS nullable,"
                    "COLUMN_DEFAULT AS default_value FROM information_schema.columns "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_agent' "
                    "AND COLUMN_NAME=%s", (column,),
                )
                value = cursor.fetchone()
                valid = (value is not None and value["column_type"].lower() == "bigint unsigned"
                         and value["nullable"] == "YES" and value["default_value"] is None)
                cursor.execute(
                    "SELECT REFERENCED_TABLE_NAME AS target_table,"
                    "REFERENCED_COLUMN_NAME AS target_column FROM information_schema."
                    "key_column_usage WHERE TABLE_SCHEMA=DATABASE() "
                    "AND TABLE_NAME='agent_bot_agent' AND COLUMN_NAME=%s "
                    "AND REFERENCED_TABLE_NAME IS NOT NULL", (column,),
                )
                value = cursor.fetchone()
                foreign = (value is not None and value["target_table"] == "agent_bot_ai_model"
                           and value["target_column"] == "id")
        if not valid or not foreign:
            raise UpgradeError("Agent 媒体模型字段或外键不匹配，停止升级。")


def _upgrade_personality(connection: Any, backend: str, script: str) -> None:
    """仅按人格列已提交状态恢复增量，不重放 ADD 或改写既有角色与非空人格。"""
    column = _personality_column(connection, backend)
    statements = split_sql(script)
    with connection.cursor() as cursor:
        if column is None:
            cursor.execute(statements[0])
            column = _personality_column(connection, backend)
        if backend == "mysql" and column == ("mediumtext", False, None):
            # ADD 已提交时只恢复回填和非空约束；UPDATE 仅触及本次新增列的 NULL。
            for statement in statements[1:]:
                cursor.execute(statement)
    _validate_personality(connection, backend)


def _mcp_usage_prompt_column(connection: Any, backend: str) -> tuple[str, bool, Any] | None:
    """读取 MCP 使用规则列，区分尚未新增与 MySQL 隐式提交的中间状态。"""
    with connection.cursor() as cursor:
        if backend == "mysql":
            cursor.execute(
                "SELECT DATA_TYPE AS data_type,IS_NULLABLE AS is_nullable,"
                "COLUMN_DEFAULT AS column_default FROM information_schema.columns "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_mcp' "
                "AND COLUMN_NAME='usage_prompt'"
            )
            row = cursor.fetchone()
            if row:
                return row["data_type"], row["is_nullable"] == "NO", row["column_default"]
            return None
        cursor.execute("PRAGMA table_info(agent_bot_mcp)")
        for row in cursor.fetchall():
            if row["name"] == "usage_prompt":
                return row["type"].lower(), bool(row["notnull"]), row["dflt_value"]
    return None


def _validate_mcp_usage_prompt(connection: Any, backend: str) -> None:
    """校验 MCP 使用规则列与完整初始化结构一致。"""
    expected = ("mediumtext", True, None) if backend == "mysql" else ("text", True, "''")
    if _mcp_usage_prompt_column(connection, backend) != expected:
        raise UpgradeError("MCP 使用规则字段结构不匹配，停止启动；请核对 MCP 增量。")


def _upgrade_mcp_usage_prompt(connection: Any, backend: str, script: str) -> None:
    """恢复 MySQL 非空文本列迁移，避免旧数据阻止新增列。"""
    if backend == "sqlite":
        if _mcp_usage_prompt_column(connection, backend) is None:
            _execute(connection, script)
        _validate_mcp_usage_prompt(connection, backend)
        return
    column = _mcp_usage_prompt_column(connection, backend)
    with connection.cursor() as cursor:
        if column is None:
            cursor.execute(
                "ALTER TABLE agent_bot_mcp ADD COLUMN usage_prompt MEDIUMTEXT NULL"
            )
            column = _mcp_usage_prompt_column(connection, backend)
        if column == ("mediumtext", False, None):
            cursor.execute(
                "UPDATE agent_bot_mcp SET usage_prompt='' WHERE usage_prompt IS NULL"
            )
            cursor.execute(
                "ALTER TABLE agent_bot_mcp MODIFY COLUMN usage_prompt MEDIUMTEXT NOT NULL"
            )
    _validate_mcp_usage_prompt(connection, backend)


def _upgrade_call_classification(connection: Any, backend: str, script: str) -> None:
    """按已提交的生成列和索引恢复中断，拒绝普通列或错误索引冒充分类结构。"""
    statements = split_sql(script)
    with connection.cursor() as cursor:
        if "system_kind" not in _schema(connection, backend).get("agent_bot_call_record", set()):
            cursor.execute(statements[0])
        if backend == "sqlite":
            cursor.execute("PRAGMA table_xinfo(agent_bot_call_record)")
            column = next(row for row in cursor.fetchall() if row["name"] == "system_kind")
            generated = column["hidden"] == 2 and column["type"].lower() == "text"
            cursor.execute("PRAGMA index_info(idx_call_system_time)")
            indexed = tuple(row["name"] for row in sorted(
                cursor.fetchall(), key=lambda row: row["seqno"],
            ))
        else:
            cursor.execute(
                "SELECT EXTRA AS extra,COLUMN_TYPE AS column_type "
                "FROM information_schema.columns WHERE TABLE_SCHEMA=DATABASE() "
                "AND TABLE_NAME='agent_bot_call_record' AND COLUMN_NAME='system_kind'"
            )
            column = cursor.fetchone()
            generated = column["extra"] == "VIRTUAL GENERATED" and (
                column["column_type"].lower() == "varchar(16)"
            )
            cursor.execute("SHOW INDEX FROM agent_bot_call_record "
                           "WHERE Key_name='idx_call_system_time'")
            indexed = tuple(row["Column_name"] for row in sorted(
                cursor.fetchall(), key=lambda row: row["Seq_in_index"],
            ))
        if not generated or (indexed and indexed != ("system_kind", "create_time", "id")):
            raise UpgradeError("调用记录分类列或索引结构不匹配，停止启动；请核对分类增量。")
        if not indexed:
            cursor.execute(statements[1])


def _ensure_call_read_indexes(
    connection: Any, backend: str, script: str | None = None,
) -> None:
    """迁移时恢复已提交的列与索引；已有流水仅核验，残缺结构须停止启动。"""
    statements = split_sql(script) if script is not None else []
    indexes = {
        "idx_call_visible_system_time": (
            "is_failure_explanation", "system_kind", "create_time", "id",
        ),
        "idx_call_session_request": ("session_Id", "request_id"),
    }
    with connection.cursor() as cursor:
        if (statements and "is_failure_explanation"
                not in _schema(connection, backend).get("agent_bot_call_record", set())):
            cursor.execute(statements[0])
        if backend == "sqlite":
            cursor.execute("PRAGMA table_xinfo(agent_bot_call_record)")
            column = next((row for row in cursor.fetchall()
                           if row["name"] == "is_failure_explanation"), None)
            generated = column and column["hidden"] == 2 and column["type"] == "INTEGER"
        else:
            cursor.execute(
                "SELECT EXTRA AS extra,COLUMN_TYPE AS column_type "
                "FROM information_schema.columns WHERE TABLE_SCHEMA=DATABASE() "
                "AND TABLE_NAME='agent_bot_call_record' AND COLUMN_NAME='is_failure_explanation'"
            )
            column = cursor.fetchone()
            generated = column and column["extra"] == "VIRTUAL GENERATED" and (
                column["column_type"].lower() in {"tinyint", "tinyint(4)"}
            )
        if not generated:
            raise UpgradeError("调用记录读取生成列结构不匹配，停止启动；请核对读取索引增量。")
        for position, (name, expected) in enumerate(indexes.items(), 1):
            if backend == "sqlite":
                cursor.execute("PRAGMA index_list(agent_bot_call_record)")
                index = next((row for row in cursor.fetchall() if row["name"] == name), None)
                cursor.execute(f"PRAGMA index_info({name})")
                columns = tuple(row["name"] for row in sorted(
                    cursor.fetchall(), key=lambda row: row["seqno"],
                ))
                valid = index and not index["unique"] and not index["partial"]
            else:
                cursor.execute(
                    "SELECT INDEX_NAME AS index_name,NON_UNIQUE AS non_unique,"
                    "SEQ_IN_INDEX AS position,COLUMN_NAME AS column_name,SUB_PART AS sub_part "
                    "FROM information_schema.statistics "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s", ("agent_bot_call_record",),
                )
                rows = [row for row in cursor.fetchall() if row["index_name"] == name]
                columns = tuple(row["column_name"] for row in sorted(
                    rows, key=lambda row: row["position"],
                ))
                valid = rows and all(row["non_unique"] and row["sub_part"] is None for row in rows)
            if not columns and statements:
                cursor.execute(statements[position])
            elif not valid or columns != expected:
                raise UpgradeError("调用记录读取索引结构不匹配，停止启动；请核对读取索引增量。")


def _ensure_knowledge_review_index(
    connection: Any, backend: str, script: str | None = None,
) -> None:
    """恢复已提交的审核生成列和索引；成功流水仍须核验实际结构，不能静默补错。"""
    statements = split_sql(script) if script is not None else []
    with connection.cursor() as cursor:
        if (statements and "knowledge_review_status"
                not in _schema(connection, backend).get("agent_bot_call_record", set())):
            cursor.execute(statements[0])
        if backend == "sqlite":
            cursor.execute("PRAGMA table_xinfo(agent_bot_call_record)")
            column = next((row for row in cursor.fetchall()
                           if row["name"] == "knowledge_review_status"), None)
            generated = column and column["hidden"] == 2 and column["type"].lower() == "text"
            cursor.execute("SELECT sql FROM sqlite_master WHERE name='agent_bot_call_record'")
            definition = re.sub(r"\s+", "", cursor.fetchone()["sql"]).lower()
            expression = ("knowledge_review_statustextgeneratedalwaysas("
                          "json_extract(data,'$.knowledge_review.status'))virtual")
            generated = generated and expression in definition
            cursor.execute("PRAGMA index_list(agent_bot_call_record)")
            index = next((row for row in cursor.fetchall()
                          if row["name"] == "idx_call_knowledge_review"), None)
            cursor.execute("PRAGMA index_info(idx_call_knowledge_review)")
            columns = tuple(row["name"] for row in sorted(
                cursor.fetchall(), key=lambda row: row["seqno"],
            ))
            valid = index and not index["unique"] and not index["partial"]
        else:
            cursor.execute(
                "SELECT EXTRA AS extra,COLUMN_TYPE AS column_type,"
                "GENERATION_EXPRESSION AS expression FROM information_schema.columns "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='agent_bot_call_record' "
                "AND COLUMN_NAME='knowledge_review_status'"
            )
            column = cursor.fetchone()
            # MySQL information_schema 在部分版本会把生成列表达式中的引号返回为
            # 反斜杠转义；这些转义不属于实际表达式，核验时统一去除。
            expression = (re.sub(r"\s+|`|_utf8mb4|\\", "", column["expression"]).lower()
                          if column else "")
            generated = column and column["extra"] == "VIRTUAL GENERATED" and (
                column["column_type"].lower() == "varchar(16)" and expression ==
                "json_unquote(json_extract(data,'$.knowledge_review.status'))"
            )
            cursor.execute(
                "SELECT INDEX_NAME AS index_name,NON_UNIQUE AS non_unique,"
                "SEQ_IN_INDEX AS position,COLUMN_NAME AS column_name,SUB_PART AS sub_part "
                "FROM information_schema.statistics "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s", ("agent_bot_call_record",),
            )
            rows = [row for row in cursor.fetchall()
                    if row["index_name"] == "idx_call_knowledge_review"]
            columns = tuple(row["column_name"] for row in sorted(
                rows, key=lambda row: row["position"],
            ))
            valid = rows and all(row["non_unique"] and row["sub_part"] is None for row in rows)
        if not generated:
            raise UpgradeError("知识审核生成列结构不匹配，停止启动；请核对审核索引增量。")
        if not columns and statements:
            cursor.execute(statements[1])
        elif not valid or columns != ("knowledge_review_status", "id"):
            raise UpgradeError("知识审核索引结构不匹配，停止启动；请核对审核索引增量。")


def upgrade_database(
    params: DatabaseParams,
    *,
    connect: Callable[..., Any] | None = None,
    read_resource: Callable[[str], str] | None = None,
    target_version: str | None = None,
    migrations: Sequence[Migration] | None = None,
) -> UpgradeResult:
    """按版本文件中的原始片段升级，保留旧流水校验和及双后端事务边界。"""
    target = target_version or __version__
    target_key = _version(target)
    catalog = tuple(MIGRATIONS if migrations is None else migrations)
    if len({item.name for item in catalog}) != len(catalog):
        raise UpgradeError("数据库迁移清单包含重复 ID，停止启动。")
    if list(catalog) != sorted(catalog, key=lambda item: _version(item.version)):
        raise UpgradeError("数据库迁移清单未按版本排序，停止启动。")
    active = tuple(item for item in catalog if _version(item.version) <= target_key)
    reader = read_resource or read_sql_resource
    if params.backend == "sqlite" and not Path(params.sqlite_path).is_file():
        raise UpgradeError("所选 SQLite 数据库不存在，请核对路径或显式初始化新库。")
    resources = {}
    version_resource = f"{params.backend}/v0.5.7.sql#startup-versioning"
    filenames = {"agent_bot_init.sqlite.sql", version_resource}
    filenames.update(item.sqlite if params.backend == "sqlite" else item.mysql for item in active)
    for filename in sorted(filenames):
        try:
            resources[filename] = reader(filename)
        except (OSError, ValueError):
            raise UpgradeError(f"发布包缺少可用数据库升级 SQL：{filename}") from None
    try:
        expected = _expected(resources["agent_bot_init.sqlite.sql"])
    except sqlite3.Error:
        raise UpgradeError("发布包完整初始化 SQL 无效，停止数据库升级。") from None
    connector = connect or database_connector(params)
    current_step: Migration | None = None
    try:
        with closing(
            connector(
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=False,
                connect_timeout=10,
                # 启动建索引需要扫描历史归档，独立于在线业务的十秒读超时预算。
                read_timeout=300,
                write_timeout=10,
            )
        ) as connection:
            try:
                if params.backend == "mysql":
                    lock = (
                        "agent_bot_upgrade:"
                        + hashlib.sha256(params.database.encode()).hexdigest()[:32]
                    )
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT GET_LOCK(%s,%s) AS acquired", (lock, 10))
                        if cursor.fetchone()["acquired"] != 1:
                            raise UpgradeError("数据库升级锁不可用，停止启动；请等待其他实例完成。")
                # SQLite 的 BEGIN IMMEDIATE 是跨进程写锁；MySQL 命名锁不随 DDL 提交释放。
                connection.begin()
                actual = _schema(connection, params.backend)
                previous = None
                if VERSION_TABLE in actual:
                    with connection.cursor() as cursor:
                        cursor.execute(f"SELECT version FROM {VERSION_TABLE} WHERE id=1")
                        row = cursor.fetchone()
                        previous = row["version"] if row else None
                if previous is not None and _version(previous) > target_key:
                    raise UpgradeError(
                        "数据库版本高于当前程序版本，禁止自动降级，请使用相应新版程序。"
                    )
                if previous is None:
                    # 有版本记录的旧结构须先跑增量，不能拿新结构提前拒绝它。
                    baseline = {
                        name: columns
                        - ({"personality_prompt"} if name == "agent_bot_agent" else set())
                        - ({"image_model_id", "audio_model_id"}
                           if name == "agent_bot_agent" else set())
                        - ({"user_agent"} if name == "agent_bot_ai_provider" else set())
                        - ({"system_kind", "is_failure_explanation", "knowledge_review_status"}
                           if name == "agent_bot_call_record" else set())
                        - (
                            {"agent_code", "execution_context", "schedule_id",
                             "repeat_interval_seconds", "repeat_enabled"}
                            if name == "agent_bot_job" else set()
                        )
                        for name, columns in expected.items()
                    }
                    _validate(
                        actual, baseline,
                        exclude=(METADATA_TABLES | BILIBILI_TABLES | MATERIAL_CLASSIFICATION_TABLES
                                 | STICKER_TABLES | EVOLUTION_TABLES | AUTONOMY_TABLES
                                 | PERSON_STATE_TABLES
                                 | {"agent_bot_job_attempt", "agent_bot_agent_portrait",
                                    "chat_memory_buffer"}),
                    )
                    _validate_model_baseline(connection, params.backend)
                if not METADATA_TABLES <= actual.keys():
                    _execute(connection, resources[version_resource])
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"SELECT migration_id,target_version,checksum,status FROM {HISTORY_TABLE}"
                    )
                    history = {row["migration_id"]: row for row in cursor.fetchall()}
                _validate_retired_history(history, active, params.backend, target_key)
                applied = []
                for item in active:
                    script = resources[item.sqlite if params.backend == "sqlite" else item.mysql]
                    checksum = hashlib.sha256(script.encode()).hexdigest()
                    old = history.get(item.name)
                    if old and (
                        old["checksum"] != checksum or old["target_version"] != item.version
                    ):
                        if not (
                            item.name == "mcp-usage-prompt-v1"
                            and old["target_version"] == item.version
                            and old["status"] in {"applied", "failed"}
                        ) and not (
                            # 缓冲迁移仅重归档版本；相同 SQL 的已完成流水保留原凭证。
                            item.name == "memory-buffer-v1"
                            and item.version == "0.7.1"
                            and old["target_version"] == "0.7.0"
                            and old["checksum"] == checksum
                            and old["status"] == "applied"
                        ):
                            raise UpgradeError(
                                f"已登记迁移校验和或版本变化：{item.name}；请恢复匹配发布资源。"
                            )
                    if old and old["status"] == "applied":
                        continue
                    if old and not item.reentrant:
                        raise UpgradeError(
                            f"迁移 {item.name} 曾中断且不可重入，停止启动，请先修复或恢复备份。"
                        )
                    current_step = item
                    with connection.cursor() as cursor:
                        if old:
                            cursor.execute(
                                f"UPDATE {HISTORY_TABLE} SET status=%s,last_error=NULL "
                                "WHERE migration_id=%s",
                                ("applying", item.name),
                            )
                        else:
                            cursor.execute(
                                f"INSERT INTO {HISTORY_TABLE} "
                                "(migration_id,target_version,checksum,status) "
                                "VALUES (%s,%s,%s,%s)",
                                (item.name, item.version, checksum, "applying"),
                            )
                    if params.backend == "mysql":
                        connection.commit()
                    if item.name == "agent-personality-v1":
                        _upgrade_personality(connection, params.backend, script)
                    elif item.name == "agent-media-models-v1":
                        _upgrade_agent_media_models(connection, params.backend, script)
                    elif item.name == "mcp-usage-prompt-v1":
                        _upgrade_mcp_usage_prompt(connection, params.backend, script)
                    elif item.name == "call-record-classification-v1":
                        _upgrade_call_classification(connection, params.backend, script)
                    elif item.name == "call-record-read-indexes-v1":
                        _ensure_call_read_indexes(connection, params.backend, script)
                    elif item.name == "knowledge-review-index-v1":
                        _ensure_knowledge_review_index(connection, params.backend, script)
                    elif item.name == 'job-recurring-v1':
                        _ensure_job_recurring(connection, params.backend, script)
                    elif (
                        item.name == "provider-user-agent-v1"
                        and "user_agent" in _schema(connection, params.backend).get(
                            "agent_bot_ai_provider", set()
                        )
                    ):
                        # 新库初始化脚本已包含该列；只补迁移记录，避免重复执行 ALTER。
                        pass
                    elif item.name == "job-agent-execution-v1":
                        # MySQL 每次 ADD 都可能已提交；逐字段恢复，不跳过缺失的后一列。
                        for statement in split_sql(script):
                            column = re.search(r"ADD COLUMN (\w+)", statement)[1]
                            if column not in _schema(connection, params.backend).get(
                                "agent_bot_job", set()
                            ):
                                with connection.cursor() as cursor:
                                    cursor.execute(statement)
                    elif item.name == "agent-mood-recovery-v1":
                        add_column, backfill = split_sql(script)
                        # 新库已包含计时列；既有低分保留原分，只初始化计时起点。
                        columns = _schema(connection, params.backend)["agent_bot_agent_mood"]
                        with connection.cursor() as cursor:
                            if "recovery_started_at" not in columns:
                                cursor.execute(add_column)
                            cursor.execute(backfill)
                    else:
                        _execute(connection, script)
                    if item.name == 'person-profile-mood-v1':
                        _validate(_schema(connection, params.backend), {
                            key: expected[key] - {"recovery_started_at"}
                            for key in PERSON_STATE_TABLES
                        })
                    if item.name == "job-agent-execution-v1":
                        _validate_job_execution(connection, params.backend)
                    if item.name == 'agent-portrait-v1':
                        _validate(
                            _schema(connection, params.backend),
                            {'agent_bot_agent_portrait': expected['agent_bot_agent_portrait']},
                        )
                        _validate_portrait(connection, params.backend)
                    if item.name == 'persistent-agent-v1':
                        _validate(_schema(connection, params.backend),
                                  {key: expected[key] for key in AUTONOMY_TABLES})
                        _validate_autonomy(connection, params.backend)
                    with connection.cursor() as cursor:
                        cursor.execute(
                            f"UPDATE {HISTORY_TABLE} SET status=%s,"
                            "applied_at=CURRENT_TIMESTAMP,last_error=NULL "
                            "WHERE migration_id=%s",
                            ("applied", item.name),
                        )
                    if params.backend == "mysql":
                        connection.commit()
                    current_step = None
                    applied.append(item.name)
                # 历史目标和测试传入的旧清单不要求创建后续版本的缓冲表。
                if not any(item.name == "memory-buffer-v1" for item in active):
                    expected.pop("chat_memory_buffer", None)
                if not any(item.name == 'person-profile-mood-v1' for item in active):
                    for table in PERSON_STATE_TABLES:
                        expected.pop(table, None)
                elif not any(item.name == 'agent-mood-recovery-v1' for item in active):
                    expected['agent_bot_agent_mood'].discard('recovery_started_at')
                _validate(_schema(connection, params.backend), expected)
                if any(item.name == "agent-media-models-v1" for item in active):
                    _upgrade_agent_media_models(connection, params.backend, "")
                if any(item.name == "call-record-read-indexes-v1" for item in active):
                    _ensure_call_read_indexes(connection, params.backend)
                if any(item.name == "knowledge-review-index-v1" for item in active):
                    _ensure_knowledge_review_index(connection, params.backend)
                if any(item.name == "job-agent-execution-v1" for item in active):
                    _validate_job_execution(connection, params.backend)
                if any(item.name == 'job-recurring-v1' for item in active):
                    _ensure_job_recurring(connection, params.backend)
                if any(item.name == "agent-portrait-v1" for item in active):
                    _validate_portrait(connection, params.backend)
                if any(item.name == 'persistent-agent-v1' for item in active):
                    _validate_autonomy(connection, params.backend)
                if any(item.name == "agent-personality-v1" for item in active):
                    _validate_personality(connection, params.backend)
                if previous != target:
                    with connection.cursor() as cursor:
                        if previous is None:
                            cursor.execute(
                                f"INSERT INTO {VERSION_TABLE} (id,version) VALUES (1,%s)", (target,)
                            )
                        else:
                            cursor.execute(
                                f"UPDATE {VERSION_TABLE} SET version=%s,"
                                "updated_at=CURRENT_TIMESTAMP WHERE id=1",
                                (target,),
                            )
                connection.commit()
                return UpgradeResult(previous, target, tuple(applied))
            except BaseException:
                connection.rollback()
                if params.backend == "mysql" and current_step is not None:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            f"UPDATE {HISTORY_TABLE} SET status=%s,last_error=%s "
                            "WHERE migration_id=%s",
                            ("failed", "SQL_EXECUTION_FAILED", current_step.name),
                        )
                    connection.commit()
                # 连接由 closing 无条件关闭，MySQL 会话命名锁同时释放。
                raise
    except UpgradeError:
        raise
    except (pymysql.Error, ValueError, KeyError, sqlite3.Error):
        name = current_step.name if current_step else "结构核验"
        raise UpgradeError(f"数据库自动升级失败：{name}；版本未提升，请修复后重新启动。") from None
