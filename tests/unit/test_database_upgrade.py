"""启动升级使用独立临时库验证版本、事务、重入和数据保留。"""

import hashlib
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agent_bot import __version__
from agent_bot.database_upgrade import (
    MIGRATIONS,
    PERSON_STATE_TABLES,
    Migration,
    UpgradeError,
    _expected,
    _version,
    upgrade_database,
)
from agent_bot.settings import DatabaseParams
from agent_bot.sql_scripts import read_sql_file, split_sql

ROOT = Path(__file__).resolve().parents[2]


def test_four_part_release_follows_three_part_database_version():
    """普通版共用的版本比较接受四段修订版且保持三段版本顺序。"""
    assert _version("0.7.0.1") > _version("0.7.0") == _version("0.7.0.0")


def resource(name: str) -> str:
    """测试显式读取仓库版本片段，生产入口不回退源码路径。"""
    return read_sql_file(ROOT / "sql" / name)


@pytest.mark.parametrize("ending", ["", "\n", "\n\n"])
def test_version_section_preserves_checksum_input(tmp_path, ending):
    """合并文件不能修剪旧脚本的空白，否则已有迁移会校验失败。"""
    original = "-- 旧迁移\nSELECT '内容';" + ending
    path = tmp_path / "v0.6.3.sql"
    path.write_text(
        "-- BEGIN old\n" + original + "\n-- END old\n", encoding="utf-8",
    )
    assert read_sql_file(Path(str(path) + "#old")) == original


@pytest.mark.parametrize("body", [
    "-- BEGIN other\nSELECT 1;\n-- END other\n",
    "-- BEGIN old\nSELECT 1;\n-- END old\n-- BEGIN old\nSELECT 2;\n-- END old\n",
    "\n-- END old\n-- BEGIN old\nSELECT 1;\n",
])
def test_version_section_rejects_missing_duplicate_or_reversed_markers(tmp_path, body):
    """损坏的片段必须明确失败，不能执行整文件或另一段 SQL。"""
    path = tmp_path / "v0.6.3.sql"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match="SQL 迁移片段"):
        read_sql_file(Path(str(path) + "#old"))


def without_call_read_indexes(script: str) -> str:
    """模拟读取优化发布前的完整结构，保留其他功能与既有归档字段。"""
    from agent_bot.sql_scripts import split_sql

    script = re.sub(
        r",\n  -- 是否为独立失败说明子调用[^\n]*\n"
        r"  is_failure_explanation INTEGER GENERATED ALWAYS AS \(.*?\n  \) VIRTUAL",
        "", script, flags=re.S,
    )
    return ';\n'.join(statement for statement in split_sql(script)
                      if 'idx_call_visible_system_time' not in statement
                      and 'idx_call_session_request' not in statement) + ';'


def without_job_recurring(script: str) -> str:
    """模拟周期发布前的结构，旧表只移除本次新增字段及索引。"""
    from agent_bot.sql_scripts import split_sql

    script = re.sub(r'^[ \t]+(?:schedule_id TEXT NULL|repeat_interval_seconds INTEGER NULL|'
                    r'repeat_enabled INTEGER NOT NULL DEFAULT 0),\n', '', script, flags=re.M)
    return ';\n'.join(statement for statement in split_sql(script)
                      if 'uk_job_schedule_run' not in statement) + ';'


def without_knowledge_review_index(script: str) -> str:
    """还原审核索引发布前的结构，旧版本测试不能提前带入新生成列。"""
    script = re.sub(
        r",\s*(?:-- 知识审核状态投影[^\n]*\n\s*)?"
        r"knowledge_review_status TEXT GENERATED ALWAYS AS \(\s*"
        r"json_extract\(data, '\$\.knowledge_review\.status'\)\s*\) VIRTUAL",
        "", script,
    )
    return re.sub(r"CREATE INDEX IF NOT EXISTS idx_call_knowledge_review\s+"
                  r"ON agent_bot_call_record \(knowledge_review_status, id\);", "", script)


def released_resource(name: str) -> str:
    """模拟0.6.2发行包的完整结构，不要求尚未发布的持续智能体表。"""
    from agent_bot.sql_scripts import split_sql

    script = resource(name)
    if name == 'agent_bot_init.sqlite.sql':
        script = without_knowledge_review_index(script)
        script = without_call_read_indexes(script)
        script = without_job_recurring(script)
        script = script.replace("    agent_code TEXT COLLATE NOCASE NULL,\n", "").replace(
            "    execution_context TEXT NULL CHECK "
            "(execution_context IS NULL OR json_valid(execution_context)),\n", "")
        return ';\n'.join(statement for statement in split_sql(script)
                          if 'agent_bot_autonomy_' not in statement
                          and 'agent_bot_agent_portrait' not in statement
                          and 'idx_call_visible_system_time' not in statement
                          and 'idx_call_session_request' not in statement) + ';'
    return script


@pytest.fixture
def legacy_database(tmp_path):
    """模拟尚无版本记录、没有 B站表的完整 0.5.5 至 0.5.7 基线。"""
    path = tmp_path / "business.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(without_knowledge_review_index(
            without_job_recurring(resource("agent_bot_init.sqlite.sql"))))
        for name in (
            "agent_bot_agent_portrait",
            "agent_bot_autonomy_audit",
            "agent_bot_autonomy_proposal",
            "agent_bot_autonomy_episode",
            "agent_bot_autonomy_task",
            "agent_bot_autonomy_profile",
            "agent_bot_bilibili_account",
            "agent_bot_bilibili_operation",
            "agent_bot_schema_version",
            "agent_bot_schema_migration",
            "chat_material_category",
            "chat_material_tag",
            "agent_bot_sticker",
            "agent_bot_job_attempt",
        ):
            connection.execute(f"DROP TABLE IF EXISTS {name}")
        connection.execute("ALTER TABLE agent_bot_ai_provider DROP COLUMN user_agent")
        connection.execute("DROP INDEX idx_call_visible_system_time")
        connection.execute("DROP INDEX idx_call_session_request")
        connection.execute("ALTER TABLE agent_bot_call_record DROP COLUMN is_failure_explanation")
        connection.execute("DROP INDEX idx_call_system_time")
        connection.execute("ALTER TABLE agent_bot_call_record DROP COLUMN system_kind")
        connection.execute("CREATE TABLE private_business (value TEXT)")
        connection.execute("INSERT INTO private_business VALUES ('must-preserve')")
    return DatabaseParams(backend="sqlite", sqlite_path=str(path))


def query(params, statement):
    """只读取测试独立数据库并关闭连接，避免 Windows 清理临时库时被占用。"""
    with closing(sqlite3.connect(params.sqlite_path)) as connection:
        return connection.execute(statement).fetchall()


def test_mood_recovery_upgrade_preserves_scores_and_history(tmp_path):
    """心情迁移只初始化低分计时；后续无增量版本保留结构、流水和分数。"""
    path = tmp_path / 'mood-upgrade.sqlite3'
    init = resource('agent_bot_init.sqlite.sql')
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(init)
        connection.execute('ALTER TABLE agent_bot_agent_mood DROP COLUMN recovery_started_at')
        connection.executescript('''
            INSERT INTO agent_bot_agent(id,code,name,model_id,enabled,description,system_prompt,
                                        tools,max_steps,options,created_at,updated_at)
            VALUES (1,'one','One',1,1,'','','[]',1,'{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP),
                   (2,'two','Two',1,1,'','','[]',1,'{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
            INSERT INTO agent_bot_agent_mood VALUES (1,0),(2,95);
            INSERT INTO agent_bot_agent_mood_event VALUES (1,'old-event');
        ''')
    params = DatabaseParams(backend='sqlite', sqlite_path=str(path))
    upgrade_database(params, read_resource=resource, target_version='0.7.1.2')
    history = "SELECT * FROM agent_bot_schema_migration WHERE target_version<>'0.7.3'"
    before = query(params, history)
    [(started,)] = query(params, 'SELECT unixepoch()')

    result = upgrade_database(params, read_resource=resource, target_version='0.7.3')

    assert (result.previous_version, result.current_version, result.applied) == (
        '0.7.1.2', '0.7.3',
        ('agent-mood-recovery-v1', 'auto-speak-call-origin-v1'),
    )
    mood_query = 'SELECT * FROM agent_bot_agent_mood ORDER BY agent_id'
    scores = query(params, mood_query)
    [(finished,)] = query(params, 'SELECT unixepoch()')
    assert scores[0][:2] == (1, 0) and started <= scores[0][2] <= finished
    assert scores[1] == (2, 95, None)
    assert query(params, 'SELECT * FROM agent_bot_agent_mood_event') == [(1, 'old-event')]
    assert query(params, history) == before
    with closing(sqlite3.connect(':memory:')) as fresh:
        fresh.executescript(init)
        structure = 'PRAGMA table_info(agent_bot_agent_mood)'
        assert query(params, structure) == fresh.execute(structure).fetchall()
    migration_history = 'SELECT * FROM agent_bot_schema_migration'
    completed = query(params, migration_history)
    assert not upgrade_database(params, read_resource=resource, target_version='0.7.4').applied
    result = upgrade_database(params, read_resource=resource)
    assert (result.previous_version, result.current_version, result.applied) == (
        '0.7.4', __version__, (),
    )
    assert query(params, 'SELECT version FROM agent_bot_schema_version') == [(__version__,)]
    assert query(params, migration_history) == completed
    assert query(params, mood_query) == scores


def test_mood_recovery_mysql_column_matches_initialization():
    """静态核对 MySQL 初始化和增量使用相同类型、可空性和字段注释。"""
    add_column, _ = split_sql(resource('mysql/v0.7.3.sql#agent-mood-recovery-v1'))
    definition = re.search(r'^    (recovery_started_at .+),$', resource('agent_bot_init.sql'), re.M)
    assert definition and add_column.split() == (
        'ALTER TABLE agent_bot_agent_mood ADD COLUMN ' + definition[1]
    ).split()


@pytest.mark.parametrize('previous_version', ['0.7.1.1', '0.7.1.2'])
def test_patch_release_preserves_completed_071_database(tmp_path, previous_version):
    """新旧补丁构建均能补人物状态表，同时保留原结构、迁移凭证和数据。"""
    params = DatabaseParams(backend="sqlite", sqlite_path=str(tmp_path / "patch.sqlite3"))
    with closing(sqlite3.connect(params.sqlite_path)) as connection, connection:
        connection.executescript(resource("agent_bot_init.sqlite.sql"))
        for table in ('agent_bot_agent_mood_event', 'agent_bot_agent_mood',
                      'agent_bot_person_profile'):
            connection.execute(f'DROP TABLE {table}')
        connection.execute(
            "INSERT INTO chat_memory_buffer(scope_id,buffer_type,title,created_at,expires_at) "
            "VALUES('release-check','topic','保留原话题','2026-11-25','2026-11-26')"
        )
    prior = tuple(item for item in MIGRATIONS if item.name != 'person-profile-mood-v1')
    upgrade_database(params, target_version=previous_version, migrations=prior,
                     read_resource=resource)
    tables = ','.join(f"'{table}'" for table in sorted(PERSON_STATE_TABLES))
    statements = (
        f"SELECT type,name,tbl_name,sql FROM sqlite_master WHERE tbl_name NOT IN ({tables}) "
        "ORDER BY type,name",
        "SELECT * FROM agent_bot_schema_migration WHERE migration_id<>'person-profile-mood-v1' "
        "ORDER BY migration_id",
        "SELECT * FROM chat_memory_buffer ORDER BY id",
    )
    before = [query(params, statement) for statement in statements]
    result = upgrade_database(params, target_version="0.7.1.2", read_resource=resource)
    assert (result.previous_version, result.current_version, result.applied) == (
        previous_version, "0.7.1.2", ('person-profile-mood-v1',),
    )
    with closing(sqlite3.connect(':memory:')) as fresh:
        fresh.executescript(resource('agent_bot_init.sqlite.sql'))
        fresh.execute('ALTER TABLE agent_bot_agent_mood DROP COLUMN recovery_started_at')
        structure = f"SELECT sql FROM sqlite_master WHERE type='table' AND name IN ({tables}) " \
                    "ORDER BY name"
        upgraded_sql = '\n'.join(f'{sql};' for (sql,) in query(params, structure))
        fresh_sql = '\n'.join(f'{sql};' for (sql,) in fresh.execute(structure))
        assert [statement.split() for statement in split_sql(upgraded_sql)] == [
            statement.split() for statement in split_sql(fresh_sql)
        ]
    assert query(params, "SELECT version FROM agent_bot_schema_version") == [("0.7.1.2",)]
    assert [query(params, statement) for statement in statements] == before
    assert upgrade_database(params, target_version="0.7.1.2", read_resource=resource).applied == ()
    assert [query(params, statement) for statement in statements] == before


def test_unversioned_database_upgrades_and_second_start_has_no_ddl(legacy_database):
    """首次升级补 B站及版本记录，第二次启动不重复执行 DDL 或更改数据。"""
    first = upgrade_database(legacy_database, read_resource=resource)
    assert first.current_version == __version__
    assert first.previous_version is None
    assert first.applied == (
        "bilibili-v1", "comfy-plugin-v1", "material-classification-v1", "agent-personality-v1",
        "stickers-v1", "agent-evolution-v1", "evolution-independent-v2",
        "provider-user-agent-v1", "job-recovery-v1", "call-record-classification-v1",
        "persistent-agent-v1", "agent-portrait-v1", "job-agent-execution-v1",
        "call-record-read-indexes-v1", "job-recurring-v1", "knowledge-review-index-v1",
        "mcp-usage-prompt-v1",
    )
    assert query(legacy_database, "SELECT value FROM private_business") == [("must-preserve",)]
    assert query(legacy_database, "SELECT version FROM agent_bot_schema_version") == [
        (__version__,),
    ]
    second = upgrade_database(legacy_database, read_resource=resource)
    assert second.applied == () and second.previous_version == __version__
    assert query(legacy_database, "SELECT count(*) FROM agent_bot_schema_migration") == [(17,)]
    assert query(
        legacy_database,
        "SELECT count(*) FROM pragma_table_info('agent_bot_ai_provider') "
        "WHERE name='user_agent'",
    ) == [(1,)]


def test_newer_database_is_rejected_without_changing_any_rows(legacy_database):
    """旧程序不得自动降级新版数据库。"""
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute("UPDATE agent_bot_schema_version SET version='99.0.0'")
        before = list(connection.iterdump())
    with pytest.raises(UpgradeError, match="高于"):
        upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        assert list(connection.iterdump()) == before


def test_sqlite_failure_rolls_back_ddl_and_preserves_old_version(legacy_database):
    """DDL 和版本推进处于同一写事务，后续 SQL 出错不能留下半升级。"""
    from agent_bot.database_upgrade import MIGRATIONS

    upgrade_database(legacy_database, read_resource=resource)
    bad = Migration("0.6.6", "broken-test", "bad.sql", "bad.sql")

    def read(name):
        """以真实 SQL 执行中途失败，不通过 mock 假装回滚。"""
        return (
            "CREATE TABLE test_partial(id INTEGER); INSERT INTO nonexistent VALUES (1);"
            if name == "bad.sql"
            else resource(name)
        )

    with pytest.raises(UpgradeError, match="broken-test"):
        upgrade_database(
            legacy_database,
            read_resource=read,
            target_version="0.6.6",
            migrations=(*MIGRATIONS, bad),
        )
    assert query(legacy_database, "SELECT version FROM agent_bot_schema_version") == [
        (__version__,),
    ]
    assert not query(legacy_database, "SELECT name FROM sqlite_master WHERE name='test_partial'")


def test_applied_script_cannot_be_silently_rewritten(legacy_database):
    """已执行脚本的校验和改变时拒绝盖写流水。"""
    upgrade_database(legacy_database, read_resource=resource)

    def changed(name):
        """只修改已登记迁移内容，确保版本相同也会检测。"""
        changed = "\n-- changed" if name == "sqlite/v0.5.7.sql#bilibili-init" else ""
        return resource(name) + changed

    with pytest.raises(UpgradeError, match="校验和"):
        upgrade_database(legacy_database, read_resource=changed)


def test_missing_script_fails_before_version_tables_are_created(legacy_database):
    """发行包缺 SQL 时明确停止，不跳过该迁移或先登记当前版本。"""

    def missing(name):
        """模拟 wheel 中缺失当前后端增量。"""
        if name == "sqlite/v0.5.7.sql#bilibili-init":
            raise FileNotFoundError(name)
        return resource(name)

    with pytest.raises(UpgradeError, match="缺少"):
        upgrade_database(legacy_database, read_resource=missing)
    assert not query(
        legacy_database, "SELECT name FROM sqlite_master WHERE name='agent_bot_schema_version'"
    )


def test_unrecognized_old_schema_is_not_stamped_current(tmp_path):
    """缺少历史数据转换起点时，不能猜测版本或重新初始化。"""
    params = DatabaseParams(backend="sqlite", sqlite_path=str(tmp_path / "old.sqlite3"))
    with sqlite3.connect(params.sqlite_path) as connection:
        connection.execute("CREATE TABLE chat_setting(id INTEGER)")
        connection.execute("INSERT INTO chat_setting VALUES (77)")
    with pytest.raises(UpgradeError, match="旧版"):
        upgrade_database(params, read_resource=resource)
    assert query(params, "SELECT id FROM chat_setting") == [(77,)]
    assert not query(params, "SELECT name FROM sqlite_master WHERE name='agent_bot_schema_version'")


def test_two_startups_serialize_and_only_one_applies_migration(legacy_database):
    """写锁取得后重新读取版本，避免两个实例同时首次升级。"""

    def start():
        """每个线程使用自己的数据库连接模拟独立启动进程。"""
        return upgrade_database(legacy_database, read_resource=resource)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: start(), range(2)))
    assert sorted(len(result.applied) for result in results) == [0, 17]


def test_missing_existing_sqlite_file_is_not_created(tmp_path):
    """已有启动配置指向错误路径时，禁止把空新库当旧库升级。"""
    path = tmp_path / "missing.sqlite3"
    with pytest.raises(UpgradeError, match="不存在"):
        upgrade_database(
            DatabaseParams(backend="sqlite", sqlite_path=str(path)), read_resource=resource
        )
    assert not path.exists()


def test_recorded_old_version_can_add_structure_required_by_new_version(legacy_database):
    """已记录版本的旧结构要先执行增量，再核对当前完整结构。"""
    from agent_bot.database_upgrade import MIGRATIONS

    upgrade_database(legacy_database, target_version="0.6.4", migrations=MIGRATIONS,
                     read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        creation = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name='chat_workflow'"
        ).fetchone()[0]
        connection.execute("DROP TABLE chat_workflow")
    next_step = Migration("0.6.6", "new-workflow-table", "workflow.sql", "workflow.sql")
    result = upgrade_database(
        legacy_database,
        target_version="0.6.6",
        migrations=(*MIGRATIONS, next_step),
        read_resource=lambda name: creation if name == "workflow.sql" else resource(name),
    )
    assert result.applied == ("mcp-usage-prompt-v1", "new-workflow-table")
    assert result.current_version == "0.6.6"


def test_sql_splitter_preserves_quoted_semicolons_and_comment_markers():
    """防止把值中的分号切成另一条语句，注释不能改变字符串内容。"""
    from agent_bot.sql_scripts import split_sql

    assert split_sql(
        "-- ignored;\nINSERT INTO t VALUES ('a;--b'); /* skip; */ SELECT 'it''s';"
    ) == [
        "INSERT INTO t VALUES ('a;--b')",
        "SELECT 'it''s'",
    ]


def test_startup_upgrade_precedes_loading_runtime_settings(monkeypatch):
    """不能先加载依赖新表的配置，再尝试升级；失败必须阻止继续启动。"""
    from unittest.mock import Mock

    from agent_bot import bootstrap, database_upgrade

    events = []
    monkeypatch.setattr(
        database_upgrade, "upgrade_database", lambda params: events.append("upgrade")
    )
    monkeypatch.setattr(bootstrap, "load_static_config", lambda: object())
    store = Mock()
    store.load.side_effect = lambda: events.append("load") or "stored"
    monkeypatch.setattr(bootstrap, "SettingsStore", lambda *args, **kw: store)
    assert bootstrap.load_startup_settings(bootstrap.BootstrapConfig()) == "stored"
    assert events == ["upgrade", "load"]
    store.load.reset_mock()

    def fail(params):
        """升级失败后配置读取和服务装配均不应继续。"""
        raise UpgradeError("stop-before-start")

    monkeypatch.setattr(database_upgrade, "upgrade_database", fail)
    with pytest.raises(UpgradeError, match="stop-before-start"):
        bootstrap.load_startup_settings(bootstrap.BootstrapConfig())
    store.load.assert_not_called()


def test_database_upgrade_cli_reuses_startup_runner_without_initializing(monkeypatch, capsys):
    """显式升级命令不重新初始化数据库，也不启动 QQ。"""
    from unittest.mock import Mock

    from agent_bot import database_cli
    from agent_bot.database_upgrade import UpgradeResult

    params = DatabaseParams(backend="sqlite", sqlite_path="offline.sqlite3")
    monkeypatch.setattr(database_cli, "load_bootstrap_config", lambda: object())
    monkeypatch.setattr(database_cli, "database_params", lambda value: params)
    initialize = Mock()
    monkeypatch.setattr(database_cli, "initialize_database", initialize)
    upgrade = Mock(return_value=UpgradeResult("0.5.6", "0.5.7", ("bilibili-v1",)))
    monkeypatch.setattr(database_cli, "upgrade_database", upgrade)
    assert database_cli.run(["upgrade"]) == 0
    upgrade.assert_called_once_with(params)
    initialize.assert_not_called()
    assert "0.5.7" in capsys.readouterr().out
    upgrade.side_effect = UpgradeError("数据库版本高于当前程序版本")
    assert database_cli.run(["upgrade"]) == 1
    assert "高于" in capsys.readouterr().out


def test_named_model_index_must_have_the_correct_columns(legacy_database):
    """仅有同名唯一索引不足以证明完成模型身份升级。"""
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute("DROP INDEX uq_model_provider_upstream")
        connection.execute(
            "CREATE UNIQUE INDEX uq_model_provider_upstream ON agent_bot_ai_model(alias)"
        )
    with pytest.raises(UpgradeError, match="模型身份"):
        upgrade_database(legacy_database, read_resource=resource)
    assert not query(
        legacy_database, "SELECT name FROM sqlite_master WHERE name='agent_bot_schema_version'"
    )


def test_material_upgrade_keeps_legacy_rows_and_matches_fresh_schema(legacy_database, tmp_path):
    """未知历史来源不回填，增量后的列、索引及外键与完整新库保持一致。"""
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute(
            "INSERT INTO chat_material "
            "(id,entry,session_id,name,kind,mime_type,size_bytes,sha256,storage_key,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("a" * 32, "qq", "old", "old.txt", "file", "text/plain", 1,
             "a" * 64, "a" * 32, "2026-01-01 00:00:00"),
        )
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as upgraded, sqlite3.connect(
        tmp_path / "fresh.sqlite3"
    ) as fresh:
        fresh.executescript(resource("agent_bot_init.sqlite.sql"))
        assert upgraded.execute("SELECT name FROM chat_material").fetchall() == [("old.txt",)]
        for table in ("chat_material_category", "chat_material_tag"):
            assert upgraded.execute(f"SELECT * FROM {table}").fetchall() == []
            for pragma in ("table_info", "index_list", "foreign_key_list"):
                assert upgraded.execute(f"PRAGMA {pragma}({table})").fetchall() == (
                    fresh.execute(f"PRAGMA {pragma}({table})").fetchall()
                )
            for index in upgraded.execute(f"PRAGMA index_list({table})").fetchall():
                assert upgraded.execute(f"PRAGMA index_info({index[1]})").fetchall() == (
                    fresh.execute(f"PRAGMA index_info({index[1]})").fetchall()
                )


def test_material_upgrade_requires_original_table_and_orders_foreign_keys(legacy_database):
    """只允许新关联表缺失；MySQL 初始化必须先创建被外键引用的素材父表。"""
    for filename in ("agent_bot_init.sql", "agent_bot_init.sqlite.sql"):
        script = resource(filename)
        parent = script.index("CREATE TABLE IF NOT EXISTS chat_material (")
        source = script.index("CREATE TABLE IF NOT EXISTS chat_material_source (")
        for table in ("chat_material_category", "chat_material_tag"):
            assert parent < source < script.index(f"CREATE TABLE IF NOT EXISTS {table} (")
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute("DROP TABLE chat_material_source")
        connection.execute("DROP TABLE chat_material")
    with pytest.raises(UpgradeError, match="chat_material"):
        upgrade_database(legacy_database, read_resource=resource)


def test_autonomy_upgrade_from_released_version_matches_fresh_schema(legacy_database, tmp_path):
    """从 0.6.2 的十项流水补齐已发布增量，核对自治结构且二次启动零 DDL。"""
    from agent_bot.database_upgrade import AUTONOMY_TABLES

    old = upgrade_database(legacy_database, target_version='0.6.2', read_resource=released_resource)
    assert len(old.applied) == 10
    result = upgrade_database(legacy_database, read_resource=resource)
    assert result.previous_version == '0.6.2'
    assert result.applied == ('persistent-agent-v1', 'agent-portrait-v1',
                              'job-agent-execution-v1', 'call-record-read-indexes-v1',
                              'job-recurring-v1', 'knowledge-review-index-v1',
                              'mcp-usage-prompt-v1', 'agent-media-models-v1', 'memory-buffer-v1',
                              'person-profile-mood-v1')
    with sqlite3.connect(legacy_database.sqlite_path) as upgraded, sqlite3.connect(
        tmp_path / 'fresh-autonomy.db'
    ) as fresh:
        fresh.executescript(resource('agent_bot_init.sqlite.sql'))
        for table in AUTONOMY_TABLES:
            for pragma in ('table_info', 'index_list', 'foreign_key_list'):
                assert upgraded.execute(f'PRAGMA {pragma}({table})').fetchall() == (
                    fresh.execute(f'PRAGMA {pragma}({table})').fetchall())
    assert upgrade_database(legacy_database, read_resource=resource).applied == ()


def test_autonomy_invalid_existing_table_rolls_back_migration_and_version(legacy_database):
    """残缺同名表不能冒充完成，索引核验失败回滚DDL和新流水，保留原版本。"""
    upgrade_database(legacy_database, target_version='0.6.2', read_resource=released_resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.executescript(resource('sqlite/v0.6.3.sql#persistent-agent'))
        # 模拟人工建了同名同列但没有唯一约束的表，不修改SQLite内部元数据。
        columns = connection.execute('PRAGMA table_info(agent_bot_autonomy_profile)').fetchall()
        connection.execute('DROP TABLE agent_bot_autonomy_profile')
        declaration = ','.join(f'"{row[1]}" {row[2]}' for row in columns)
        connection.execute('CREATE TABLE agent_bot_autonomy_profile (' + declaration + ')')
    with pytest.raises(UpgradeError, match='索引或外键'):
        upgrade_database(legacy_database, read_resource=resource)
    assert query(legacy_database, 'SELECT version FROM agent_bot_schema_version') == [('0.6.2',)]
    assert not query(legacy_database, "SELECT migration_id FROM agent_bot_schema_migration "
                     "WHERE migration_id='persistent-agent-v1'")


def test_applied_autonomy_is_revalidated_before_every_startup(legacy_database):
    """已有applied流水不跳过实际结构核验，后续索引缺失也不能开启服务。"""
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute('DROP INDEX idx_autonomy_task_due')
    with pytest.raises(UpgradeError, match='索引或外键'):
        upgrade_database(legacy_database, read_resource=resource)



def test_portrait_supplement_upgrades_existing_063_and_matches_fresh(legacy_database, tmp_path):
    """显式建立缺少人像迁移的0.6.3基线，再升级当前版并核对重启不重复DDL。"""
    from agent_bot.database_upgrade import MIGRATIONS

    old_steps = tuple(item for item in MIGRATIONS
                      if item.name not in {"agent-portrait-v1", "job-agent-execution-v1"})

    def old_resource(name):
        """模拟尚未包含人物图功能的0.6.3完整结构。"""
        from agent_bot.sql_scripts import split_sql

        script = resource(name)
        if name == "agent_bot_init.sqlite.sql":
            script = without_knowledge_review_index(script)
            return ";\n".join(statement for statement in split_sql(script)
                               if "agent_bot_agent_portrait" not in statement) + ";"
        return script

    upgrade_database(legacy_database, target_version="0.6.3", migrations=old_steps,
                     read_resource=old_resource)
    result = upgrade_database(legacy_database, read_resource=resource)
    assert result.previous_version == "0.6.3"
    assert result.applied == ("agent-portrait-v1", "job-agent-execution-v1",
                              "knowledge-review-index-v1", "mcp-usage-prompt-v1")
    with sqlite3.connect(legacy_database.sqlite_path) as upgraded, sqlite3.connect(
        tmp_path / "fresh-portrait.db"
    ) as fresh:
        fresh.executescript(resource("agent_bot_init.sqlite.sql"))
        for pragma in ("table_info", "index_list", "foreign_key_list"):
            assert upgraded.execute(f"PRAGMA {pragma}(agent_bot_agent_portrait)").fetchall() == (
                fresh.execute(f"PRAGMA {pragma}(agent_bot_agent_portrait)").fetchall())
    assert query(legacy_database, "SELECT value FROM private_business") == [("must-preserve",)]
    assert upgrade_database(legacy_database, read_resource=resource).applied == ()


def test_portrait_constraint_corruption_stops_startup(legacy_database):
    """已有流水不能掩盖缺少级联外键的人像表，必须停止而非默认为迁移成功。"""
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute("DROP TABLE agent_bot_agent_portrait")
        connection.execute("CREATE TABLE agent_bot_agent_portrait (agent_id INTEGER PRIMARY KEY,"
                           "mime_type TEXT NOT NULL,image_data BLOB NOT NULL,"
                           "sha256 TEXT NOT NULL,updated_at DATETIME NOT NULL)")
    with pytest.raises(UpgradeError, match="级联外键"):
        upgrade_database(legacy_database, read_resource=resource)


def job_legacy_063(params):
    """模拟已登记其他0.6.3补丁、但还没有定时Agent两列的部署。"""
    from agent_bot.database_upgrade import MIGRATIONS

    previous = tuple(item for item in MIGRATIONS if item.name != "job-agent-execution-v1")

    def old_resource(name):
        """完整历史结构仅去掉尚未发布的两列，避免绕过实际ADD路径。"""
        script = resource(name)
        if name == "agent_bot_init.sqlite.sql":
            script = without_knowledge_review_index(script)
            return script.replace("    agent_code TEXT COLLATE NOCASE NULL,\n", "").replace(
                "    execution_context TEXT NULL CHECK "
                "(execution_context IS NULL OR json_valid(execution_context)),\n", "")
        return script

    with sqlite3.connect(params.sqlite_path) as connection:
        connection.execute("ALTER TABLE agent_bot_job DROP COLUMN agent_code")
        connection.execute("ALTER TABLE agent_bot_job DROP COLUMN execution_context")
    upgrade_database(params, target_version="0.6.3", migrations=previous,
                     read_resource=old_resource)


def test_job_execution_upgrades_existing_063_without_rewriting_old_task(legacy_database):
    """同版本补迁移只加可空列，旧任务和外部业务数据原样保留。"""
    job_legacy_063(legacy_database)
    result = upgrade_database(legacy_database, read_resource=resource)
    assert result.previous_version == "0.6.3"
    assert result.applied == ("job-agent-execution-v1", "knowledge-review-index-v1",
                              "mcp-usage-prompt-v1")
    assert query(legacy_database, "SELECT value FROM private_business") == [("must-preserve",)]
    assert upgrade_database(legacy_database, read_resource=resource).applied == ()


def test_job_execution_wrong_existing_column_stops_startup(legacy_database):
    """错误的同名字段不能因迁移已登记而被跳过核验。"""
    upgrade_database(legacy_database, read_resource=resource)
    with sqlite3.connect(legacy_database.sqlite_path) as connection:
        connection.execute("ALTER TABLE agent_bot_job DROP COLUMN agent_code")
        connection.execute("ALTER TABLE agent_bot_job ADD COLUMN agent_code INTEGER NULL")
    with pytest.raises(UpgradeError, match="Job Agent 执行字段结构不匹配"):
        upgrade_database(legacy_database, read_resource=resource)


@pytest.mark.parametrize("previous_version", [None, "0.6.7", "0.7.0", __version__])
def test_memory_buffer_upgrade_preserves_data_and_matches_fresh_schema(
    tmp_path: Path, previous_version: str | None,
) -> None:
    """已发布旧版及同版本库升级到当前版本，保留历史流水和业务数据且不重复迁移。"""
    path = tmp_path / "memory-buffer.sqlite3"
    init = resource("agent_bot_init.sqlite.sql")
    with closing(sqlite3.connect(path)) as old, old:
        old.executescript(init)
        old.execute("DROP TABLE chat_memory_buffer")
        old.execute("CREATE TABLE private_business (value TEXT)")
        old.execute("INSERT INTO private_business VALUES ('must-preserve')")
    params = DatabaseParams(backend="sqlite", sqlite_path=str(path))
    if previous_version is not None:
        prior = tuple(item for item in MIGRATIONS if item.name != "memory-buffer-v1")
        upgrade_database(params, target_version=previous_version, migrations=prior,
                         read_resource=resource)
    else:
        with closing(sqlite3.connect(path)) as old, old:
            old.execute("DROP TABLE agent_bot_schema_migration")
            old.execute("DROP TABLE agent_bot_schema_version")
    assert not query(params, "SELECT name FROM sqlite_master WHERE name='chat_memory_buffer'")
    history = "SELECT migration_id,target_version,checksum,status FROM agent_bot_schema_migration"
    before = query(params, history) if previous_version is not None else []

    result = upgrade_database(params, read_resource=resource)
    assert result.previous_version == previous_version
    assert result.current_version == __version__
    assert "memory-buffer-v1" in result.applied
    if previous_version == __version__:
        assert result.applied == ("memory-buffer-v1",)
    assert set(before) <= set(query(params, history))
    assert query(
        params, "SELECT target_version,status FROM agent_bot_schema_migration "
        "WHERE migration_id='memory-buffer-v1'",
    ) == [("0.7.1", "applied")]
    assert query(params, "SELECT value FROM private_business") == [("must-preserve",)]
    assert upgrade_database(params, read_resource=resource).applied == ()

    schema_query = ("SELECT type,name FROM sqlite_master "
                    "WHERE tbl_name='chat_memory_buffer' ORDER BY type,name")
    with closing(sqlite3.connect(path)) as upgraded, closing(sqlite3.connect(":memory:")) as fresh:
        fresh.executescript(init)
        assert upgraded.execute(schema_query).fetchall() == fresh.execute(schema_query).fetchall()
        for name in ("idx_memory_buffer_active", "idx_memory_buffer_topic",
                     "idx_memory_buffer_expiry"):
            assert upgraded.execute(f"PRAGMA index_info({name})").fetchall() == (
                fresh.execute(f"PRAGMA index_info({name})").fetchall()
            )
        upgraded.execute("PRAGMA foreign_keys=ON")
        upgraded.execute(
            "INSERT INTO chat_memory_buffer(id,scope_id,buffer_type,title,created_at,expires_at) "
            "VALUES (1,'scope-a','topic','话题','2026-11-24','2026-11-25')"
        )
        insert = (
            "INSERT INTO chat_memory_buffer(scope_id,buffer_type,topic_id,source_event_id,"
            "content,observed_at,created_at,expires_at,promoted_at) "
            "VALUES (?,?,?,?,'内容','2026-11-24','2026-11-24','2026-11-25',?)"
        )
        upgraded.execute(insert, ("scope-a", "message", 1, "event", None))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            upgraded.execute(insert, ("scope-b", "message", 1, "event", None))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            upgraded.execute(insert, ("scope-a", "ttl", None, "event", None))
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            upgraded.execute(insert, ("scope-a", "ttl", None, "other", "2026-11-24"))


@pytest.mark.parametrize("history_version,status,changed,accepted", [
    ("0.7.0", "applied", False, True),
    ("0.7.1", "applied", False, True),
    ("0.7.0", "applied", True, False),
    ("0.7.0", "applying", False, False),
    ("0.7.0", "failed", False, False),
    ("0.7.0.1", "applied", False, False),
    ("0.6.7", "applied", False, False),
])
def test_memory_buffer_rearchived_history_is_preserved(
    tmp_path, history_version, status, changed, accepted,
):
    """仅接受相同 SQL 的已完成旧流水，升级与再次启动均保留缓冲数据及原始凭证。"""
    item = next(item for item in MIGRATIONS if item.name == "memory-buffer-v1")
    script = resource(item.sqlite) + ("\n-- changed" if changed else "")
    checksum = hashlib.sha256(script.encode()).hexdigest()
    params = DatabaseParams(backend="sqlite", sqlite_path=str(tmp_path / "rearchived.sqlite3"))
    with closing(sqlite3.connect(params.sqlite_path)) as connection, connection:
        connection.executescript(resource("agent_bot_init.sqlite.sql"))
        connection.execute("INSERT INTO agent_bot_schema_version(id,version) VALUES(1,'0.7.0')")
        connection.execute(
            "INSERT INTO agent_bot_schema_migration "
            "(migration_id,target_version,checksum,status,applied_at) VALUES(?,?,?,?,?)",
            (item.name, history_version, checksum, status, "2026-11-24 12:00:00"),
        )
        connection.execute(
            "INSERT INTO chat_memory_buffer(scope_id,buffer_type,title,created_at,expires_at) "
            "VALUES('scope-a','topic','保留原话题','2026-11-24','2026-11-26')"
        )
    history = query(params, "SELECT * FROM agent_bot_schema_migration")
    buffer = query(params, "SELECT * FROM chat_memory_buffer")
    if accepted:
        result = upgrade_database(params, migrations=(item,), read_resource=resource)
        assert (result.previous_version, result.current_version, result.applied) == (
            "0.7.0", __version__, (),
        )
        again = upgrade_database(params, migrations=(item,), read_resource=resource)
        assert again.previous_version == __version__ and again.applied == ()
    else:
        with pytest.raises(UpgradeError, match="已登记迁移校验和或版本变化：memory-buffer-v1"):
            upgrade_database(params, migrations=(item,), read_resource=resource)
    assert query(params, "SELECT version FROM agent_bot_schema_version") == [
        (__version__ if accepted else "0.7.0",),
    ]
    assert query(params, "SELECT * FROM agent_bot_schema_migration") == history
    assert query(params, "SELECT * FROM chat_memory_buffer") == buffer


@pytest.mark.parametrize("history_version,status,changed,accepted", [
    ("0.7.0", "applied", False, True),
    ("0.7.0", "applied", True, False),
    ("0.7.0", "applying", False, False),
    ("0.7.0", "failed", False, False),
    ("0.7.0.1", "applied", False, False),
])
def test_mysql_memory_buffer_rearchived_history_is_preserved(
    history_version, status, changed, accepted,
):
    """MySQL 使用实际发布 SQL 校验；只推进总版本，不执行 DDL 或改写旧流水。"""
    item = next(item for item in MIGRATIONS if item.name == "memory-buffer-v1")
    script = resource(item.mysql) + ("\n-- changed" if changed else "")
    history = {
        "migration_id": item.name, "target_version": history_version,
        "checksum": hashlib.sha256(script.encode()).hexdigest(), "status": status,
    }
    columns = [
        {"table_name": table, "column_name": column}
        for table, names in _expected(resource("agent_bot_init.sqlite.sql")).items()
        for column in names
    ]
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [{"acquired": 1}, {"version": "0.7.0"}]
    cursor.fetchall.side_effect = [columns, [history], columns]
    params = DatabaseParams(backend="mysql", database="offline_memory_rearchive")
    connector = MagicMock(return_value=connection)
    if accepted:
        result = upgrade_database(
            params, connect=connector, migrations=(item,), read_resource=resource,
        )
        assert (result.previous_version, result.current_version, result.applied) == (
            "0.7.0", __version__, (),
        )
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()
    else:
        with pytest.raises(UpgradeError, match="已登记迁移校验和或版本变化：memory-buffer-v1"):
            upgrade_database(
                params, connect=connector, migrations=(item,), read_resource=resource,
            )
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
    writes = [entry for entry in cursor.execute.call_args_list
              if not entry.args[0].startswith("SELECT")]
    assert len(writes) == int(accepted)
    if accepted:
        assert writes[0].args[0].startswith("UPDATE agent_bot_schema_version SET version=")
        assert writes[0].args[1] == (__version__,)
    connection.close.assert_called_once()
