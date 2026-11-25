"""验证 Agent 发布资源、版本一致性和回退时的配置保留。"""
import json
import re
from pathlib import Path

import tomllib

from _fake_mysql import FakeMySQL
from agent_bot.config import RuntimeConfig
from agent_bot.settings import DatabaseParams, SettingsStore, runtime_config_to_plain_values
from agent_bot.sql_scripts import read_sql_file


def test_new_settings_cas_preserves_existing_credentials_and_budgets():
    db = FakeMySQL()
    store = SettingsStore(
        DatabaseParams("localhost", 3306, "offline", "offline", "offline"), connect=db.connect
    )
    config = RuntimeConfig(
        onebot_v11_access_token="offline-token-with-at-least-thirty-two-characters",
        chat_session_secret="offline-secret-with-at-least-thirty-two-characters",
        chat_agent_max_steps=2,
        chat_mcp_services=("docs",),
    )
    first = store.initialize(config)
    values = runtime_config_to_plain_values(first.config)
    values.update(
        chat_python_agent_code="helper",
    )
    updated = store.save(values, expected_revision=first.revision)
    assert updated.revision == 2 and updated.config.chat_python_agent_code == "helper"
    values = runtime_config_to_plain_values(updated.config)
    for name in (
        "chat_python_agent_code",
    ):
        values.pop(name)
    restored = store.save(values, expected_revision=updated.revision)
    assert restored.config.chat_python_agent_code is None
    assert restored.config.chat_agent_max_steps == 2
    assert restored.config.chat_mcp_services == ["docs"]
    assert restored.config.onebot_v11_access_token == config.onebot_v11_access_token


def test_agent_sql_is_a_packaged_nondestructive_resource():
    """旧 Agent 建表片段在过渡版本合集内仍可读取且不删除历史表。"""
    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    resources = project["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert (
        resources["sql/script/mysql/v0.5.5.sql"]
        == "agent_bot/resources/script/mysql/v0.5.5.sql"
    )
    sql = read_sql_file(root / "sql/script/mysql/v0.5.5.sql#agent_bot_agent_init")
    assert not re.search(r"\bDROP\b", sql, re.I)
    assert sql.count("CREATE TABLE IF NOT EXISTS") == 7


def test_package_versions_match():
    """源码、Python 锁文件和前端两份声明必须属于同一发布版本。"""
    import agent_bot

    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    package = next(item for item in lock["package"] if item["name"] == "taobot")
    web = json.loads((root / "web/package.json").read_text(encoding="utf-8"))
    web_lock = json.loads((root / "web/package-lock.json").read_text(encoding="utf-8"))
    assert agent_bot.__version__ == project["project"]["version"] == "0.7.1.1"
    assert package["version"] == web["version"] == agent_bot.__version__
    assert web_lock["version"] == web_lock["packages"][""]["version"] == agent_bot.__version__
