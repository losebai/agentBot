"""用独立数据库验证已拆出功能的历史凭证，不连接实际业务库或租户仓库。"""

import sqlite3
from functools import partial

import pytest
from tests.unit.test_database_upgrade import legacy_database, resource  # noqa: F401
from tests.unit.test_database_upgrade_mysql import mysql_factory

from agent_bot.database_upgrade import UpgradeError, upgrade_database
from agent_bot.settings import DatabaseParams

CHECKSUMS = {
    "mysql": "6b8d84a0aaf454c50c521dc57957d47de1f08e27b52a71e6a0892e14d5e2fc90",
    "sqlite": "5b44b134bf271ff61308de9c77b171bc3e79ca8460b4fa025fdf068757232e97",
}


@pytest.fixture(params=("sqlite", "mysql"))
def recorded_database(request, legacy_database):  # noqa: F811
    """两种后端均完成主程序升级，MySQL 使用现有协议替身模拟。"""
    params = legacy_database
    connect = None
    if request.param == "mysql":
        params = DatabaseParams(backend="mysql", database="offline")
        connect, _ = mysql_factory(legacy_database)
    run = partial(upgrade_database, params, connect=connect, read_resource=resource)
    run()
    return legacy_database.sqlite_path, params.backend, run


def record_retired_history(path, backend, **overrides):
    """写入待核对的历史流水，内容只来自本测试创建的数据。"""
    row = {
        "migration_id": "tenant-management-v1",
        "target_version": "0.6.3",
        "checksum": CHECKSUMS[backend],
        "status": "applied",
    } | overrides
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO agent_bot_schema_migration "
            "(migration_id,target_version,checksum,status) VALUES (?,?,?,?)",
            tuple(row.values()),
        )


def snapshot(path):
    """对比完整测试库，防止兼容校验删除数据、重写流水或执行旧增量。"""
    with sqlite3.connect(path) as connection:
        return list(connection.iterdump())


def test_completed_retired_history_preserves_all_rows(recorded_database):
    """已有完成凭证可启动；新库不创建租户表，历史租户表和流水均保留。"""
    path, backend, run = recorded_database
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'agent_bot_tenant%'"
        ).fetchall() == []
        connection.execute("CREATE TABLE agent_bot_tenant(id INTEGER PRIMARY KEY, name TEXT)")
        connection.execute("INSERT INTO agent_bot_tenant VALUES (1,'preserve-retired-data')")
    record_retired_history(path, backend)
    before = snapshot(path)

    assert run().applied == ()
    assert snapshot(path) == before


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"migration_id": "unknown-extension-v1"}, "未登记"),
        ({"target_version": "0.6.2"}, "校验和或版本"),
        ({"target_version": "0.6.4"}, "校验和或版本"),
        ({"checksum": "0" * 64}, "校验和或版本"),
        ({"status": "applying"}, "尚未完成"),
        ({"status": "failed"}, "尚未完成"),
    ],
)
def test_invalid_retired_history_is_rejected_without_changes(
    recorded_database, overrides, message,
):
    """未知、篡改和中断流水均失败，主程序不能猜测恢复已经移除的功能。"""
    path, backend, run = recorded_database
    record_retired_history(path, backend, **overrides)
    before = snapshot(path)

    with pytest.raises(UpgradeError, match=message):
        run()
    assert snapshot(path) == before


def test_retired_checksum_must_match_selected_backend(recorded_database):
    """同一迁移的另一后端校验和不能冒充当前后端的已完成凭证。"""
    path, backend, run = recorded_database
    other = "mysql" if backend == "sqlite" else "sqlite"
    record_retired_history(path, backend, checksum=CHECKSUMS[other])
    before = snapshot(path)

    with pytest.raises(UpgradeError, match="校验和或版本"):
        run()
    assert snapshot(path) == before


def test_retired_history_does_not_allow_older_target(recorded_database):
    """历史例外不能让旧版本接受未来才完成的增量，即使版本标记尚未推进。"""
    path, backend, run = recorded_database
    record_retired_history(path, backend)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE agent_bot_schema_version SET version='0.6.2'")
        # 只保留旧版本所知的有效流水，以单独验证历史兼容条目的版本边界。
        connection.execute(
            "DELETE FROM agent_bot_schema_migration "
            "WHERE target_version='0.6.3' AND migration_id<>'tenant-management-v1'"
        )
    before = snapshot(path)

    with pytest.raises(UpgradeError, match="未登记"):
        run(target_version="0.6.2")
    assert snapshot(path) == before
