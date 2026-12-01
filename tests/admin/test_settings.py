"""Configuration management must preserve secrets, validation and revision semantics."""

import pytest
from pydantic import ValidationError


def service(store, runtime):
    """Import the new service at test time so the missing implementation fails clearly."""
    from agent_bot.admin.settings import SettingsService

    return SettingsService(store, runtime)


def update(revision, **values):
    """Build a typed partial update through the public request model."""
    from agent_bot.admin.models import SettingsUpdate

    return SettingsUpdate(expected_revision=revision, values=values)


def test_memory_cron_requires_valid_expression_before_saving(admin_store, admin_runtime):
    """无效表达式不推进修订；开关和定时配置一起保存并重新读取。"""
    manager = service(admin_store, admin_runtime)
    for cron in ('', '60 3 * * *', '*/0 3 * * *', '0 3 * *'):
        with pytest.raises(ValidationError, match='chat_auto_decision_memory_cron'):
            manager.update(update(1, chat_auto_decision_memory_trigger_mode='cron',
                                  chat_auto_decision_memory_cron=cron))
    assert manager.read().database_revision == 1
    manager.update(update(1, chat_auto_decision_person_profile_enabled=False,
                          chat_auto_decision_memory_trigger_mode='cron',
                          chat_auto_decision_memory_cron='0,30 3-5/2 * * 1-5'))
    saved = admin_store.load().config
    assert saved.chat_auto_decision_person_profile_enabled is False
    assert saved.chat_auto_decision_memory_trigger_mode == 'cron'
    assert saved.chat_auto_decision_memory_cron == '0,30 3-5/2 * * 1-5'


def test_read_never_discloses_secrets(admin_store, admin_runtime):
    snapshot = service(admin_store, admin_runtime).read()
    body = snapshot.model_dump_json()
    assert "offline-role-secret" not in body
    assert "offline-onebot-token" not in body
    field = next(item for item in snapshot.fields if item.name == "chat_naraka_default_role_id")
    assert field.value is None and field.secret_is_set
    assert snapshot.database_revision == snapshot.applied_revision == 1


def test_removed_search_binding_is_ignored_and_cleaned_on_save(
    admin_store, admin_runtime, fake_mysql,
):
    """旧搜索绑定不再进入配置或影响请求，正常保存会清除历史数据库行。"""
    fake_mysql.table.append({
        "config_key": "chat_python_search_mcp_code", "config_value": '"search"',
    })
    fake_mysql.commit()
    manager = service(admin_store, admin_runtime)
    assert "chat_python_search_mcp_code" not in {
        item.name for item in manager.read().fields
    }
    result = manager.update(update(1, chat_llm_temperature=0.4))
    assert "chat_python_search_mcp_code" not in {item.name for item in result.fields}
    assert not hasattr(admin_store.load().config, "chat_python_search_mcp_code")
    assert "chat_python_search_mcp_code" not in admin_store.load_values()[0]


@pytest.mark.parametrize("name", ["chat_model", "chat_vision_model", "chat_image_model"])
def test_retired_model_settings_are_ignored_removed_and_rejected(
    admin_store, admin_runtime, fake_mysql, name,
):
    """旧原始文本不阻止加载；API 拒绝旧字段，正常保存后清除历史行。"""
    fake_mysql.table.append({"config_key": name, "config_value": "retired-raw-model"})
    fake_mysql.commit()
    manager = service(admin_store, admin_runtime)
    assert name not in {field.name for field in manager.read().fields}
    with pytest.raises(ValidationError):
        update(1, **{name: "replacement"})
    manager.update(update(1, chat_llm_temperature=0.4))
    assert name not in admin_store.load_values()[0]
    assert all(row["config_key"] != name for row in fake_mysql.table)


def test_structured_values_use_json_kind_without_confusing_generic_element_types(
    admin_store, admin_runtime,
):
    """dict[str, str] 和包含标量输入类型的群列表仍须以对象或数组展示。"""
    fields = {item.name: item for item in service(admin_store, admin_runtime).read().fields}
    for name in ("chat_keyword_at_replies", "onebot_v11_api_roots", "chat_auto_speak_groups"):
        assert isinstance(fields[name].value, (dict, list))
        assert fields[name].kind == "json", name
    for field in fields.values():
        if isinstance(field.value, (dict, list)):
            assert field.kind == "json", field.name
    assert fields["chat_llm_reasoning_effort"].kind == "string"
    assert fields["chat_llm_temperature"].kind == "number"


def test_partial_update_preserves_omitted_secret(admin_store, admin_runtime):
    result = service(admin_store, admin_runtime).update(
        update(1, chat_llm_temperature=0.4)
    )
    saved = admin_store.load()
    assert (saved.config.chat_naraka_default_role_id
            == admin_runtime.config.chat_naraka_default_role_id)
    assert saved.config.chat_llm_temperature == 0.4
    assert result.database_revision == 2 and result.applied_revision == 1


def test_optional_secret_can_be_explicitly_cleared(admin_store, admin_runtime):
    service(admin_store, admin_runtime).update(update(1, chat_naraka_default_role_id=None))
    assert admin_store.load().config.chat_naraka_default_role_id is None


@pytest.mark.parametrize("maximum", [None, 5, 50, 10000])
def test_tool_call_budget_can_be_saved_without_builtin_ceiling(
    admin_store, admin_runtime, maximum,
):
    """设置持久化正整数或无限制，旧联网预算隐藏且不影响统一配置。"""
    manager = service(admin_store, admin_runtime)
    result = manager.update(update(1, chat_agent_max_steps=maximum))
    fields = {item.name: item for item in result.fields}
    assert fields["chat_agent_max_steps"].value == maximum
    assert "chat_web_search_max_steps" not in fields
    assert admin_store.load().config.chat_agent_max_steps == maximum


def test_robot_system_prompt_can_be_explicitly_cleared(admin_store, admin_runtime):
    """管理页保存空提示词后，读取仍返回空值而不是初始默认文本。"""
    manager = service(admin_store, admin_runtime)
    manager.update(update(1, chat_system_prompt=""))
    assert admin_store.load().config.chat_system_prompt == ""
    field = next(item for item in manager.read().fields if item.name == "chat_system_prompt")
    assert field.value == ""


def test_unified_decision_fields_save_together_without_restart(admin_store, admin_runtime):
    """总开关与独立模型原子保存，页面元数据保留热刷新语义。"""
    manager = service(admin_store, admin_runtime)
    values = {
        "chat_auto_decision_enabled": True, "chat_auto_decision_model": "model:9",
        "chat_auto_speak_llm_prompt": "之前的自动回复规则",
        "chat_auto_decision_timeout_seconds": 12.5,
    }
    result = manager.update(update(1, **values))
    saved = admin_store.load()
    fields = {field.name: field for field in result.fields}
    assert "chat_auto_decision_prompt" not in fields
    assert result.database_revision == 2 and result.applied_revision == 1
    for name, value in values.items():
        assert getattr(saved.config, name) == value
        assert fields[name].value == value
        assert not fields[name].restart_required


def test_unified_decision_missing_model_does_not_consume_revision(admin_store, admin_runtime):
    """只启用但不选择模型时整次保存失败，原配置和版本保持可重试。"""
    with pytest.raises(ValidationError):
        service(admin_store, admin_runtime).update(update(1, chat_auto_decision_enabled=True))
    assert admin_store.load().revision == 1
    assert not admin_store.load().config.chat_auto_decision_enabled


def test_hindsight_settings_are_runtime_and_hide_the_api_key(admin_store, admin_runtime):
    """未配置时可以输入 URL，只有完整端点可启用，且读回不含凭据。"""
    manager = service(admin_store, admin_runtime)
    initial = {field.name: field for field in manager.read().fields}
    address = initial["chat_memory_hindsight_url"]
    assert address.kind == "string" and address.nullable and address.value is None
    url = "https://hindsight.example.invalid/"
    with pytest.raises(ValidationError):
        manager.update(update(1, chat_memory_hindsight_url=url))
    result = manager.update(update(1, chat_memory_hindsight_url=url,
                                   chat_memory_hindsight_bank="memory",
                                   chat_memory_hindsight_api_key="offline-secret"))
    fields = {field.name: field for field in result.fields}
    assert fields["chat_memory_hindsight_url"].value == url
    secret = fields["chat_memory_hindsight_api_key"]
    assert secret.kind == "secret" and secret.value is None and secret.secret_is_set
    assert secret.scope == "runtime" and not secret.restart_required
    assert "offline-secret" not in result.model_dump_json()


@pytest.mark.parametrize("interval", [60, 86400])
def test_memory_maintenance_interval_is_saved_as_runtime_setting(
    admin_store, admin_runtime, interval,
):
    """维护周期在现有配置接口中可读写，保存后从数据库读回。"""
    manager = service(admin_store, admin_runtime)
    name = "chat_memory_maintenance_interval_seconds"
    initial = next(field for field in manager.read().fields if field.name == name)
    assert initial.value == 3600 and initial.kind == "number" and not initial.restart_required
    saved = manager.update(update(1, **{name: interval}))
    assert next(field for field in saved.fields if field.name == name).value == interval
    assert admin_store.load().config.chat_memory_maintenance_interval_seconds == interval


@pytest.mark.parametrize("interval", [59, 86401, 60.5])
def test_memory_maintenance_interval_rejects_invalid_values(admin_store, admin_runtime, interval):
    """越界和小数值不会替换原配置。"""
    with pytest.raises(ValidationError):
        service(admin_store, admin_runtime).update(
            update(1, chat_memory_maintenance_interval_seconds=interval),
        )
    assert admin_store.load().revision == 1


@pytest.mark.parametrize("maximum", [1, 120_000, 500_000, 2_000_000])
def test_context_budget_is_saved_as_runtime_setting(admin_store, admin_runtime, maximum):
    """上下文正整数预算可超过旧硬编码值，保存后等待现有热刷新而非进程重启。"""
    manager = service(admin_store, admin_runtime)
    result = manager.update(update(1, chat_llm_context_max_chars=maximum))
    field = next(f for f in result.fields if f.name == "chat_llm_context_max_chars")
    assert field.kind == "number" and field.value == maximum
    assert not field.restart_required and not field.nullable
    assert admin_store.load().config.chat_llm_context_max_chars == maximum
    assert result.database_revision == 2 and result.applied_revision == 1


@pytest.mark.parametrize("value", [0, -1, None, 1.5])
def test_context_budget_rejects_invalid_values(admin_store, admin_runtime, value):
    """上下文预算必须是正整数，不能把空值或非整数静默转换为默认值。"""
    with pytest.raises(ValidationError):
        service(admin_store, admin_runtime).update(update(1, chat_llm_context_max_chars=value))
    assert admin_store.load().revision == 1


@pytest.mark.parametrize("percent", [0.1, 65.5, 80, 100])
def test_context_compression_threshold_is_saved_without_restart(
    admin_store, admin_runtime, percent,
):
    """阈值与字符预算共同保存，热刷新前仍显示当前运行版本。"""
    manager = service(admin_store, admin_runtime)
    result = manager.update(update(
        1, chat_llm_context_max_chars=64_000,
        chat_llm_context_compression_threshold_percent=percent,
    ))
    fields = {field.name: field for field in result.fields}
    threshold = fields["chat_llm_context_compression_threshold_percent"]
    assert threshold.value == percent and threshold.kind == "number"
    assert not threshold.restart_required and not threshold.nullable
    assert admin_store.load().config.chat_llm_context_compression_threshold_percent == percent
    assert admin_store.load().config.chat_llm_context_max_chars == 64_000
    assert result.database_revision == 2 and result.applied_revision == 1


@pytest.mark.parametrize("value", [0, -1, 100.1, None, float("inf"), float("nan")])
def test_context_compression_threshold_rejects_invalid_values(
    admin_store, admin_runtime, value,
):
    """非法阈值不能写入数据库，也不能消耗配置版本。"""
    with pytest.raises(ValidationError):
        service(admin_store, admin_runtime).update(update(
            1, chat_llm_context_compression_threshold_percent=value,
        ))
    assert admin_store.load().revision == 1


@pytest.mark.parametrize("memory_enabled", [False, True])
@pytest.mark.parametrize("compression_enabled", [False, True])
def test_memory_switches_save_independently_without_restart(
    admin_store, admin_runtime, memory_enabled, compression_enabled,
):
    """管理接口公开两个布尔开关，单独更新任一项不能覆盖另一项。"""
    manager = service(admin_store, admin_runtime)
    result = manager.update(update(
        1, chat_memory_enabled=memory_enabled,
        chat_memory_compression_enabled=compression_enabled,
    ))
    fields = {field.name: field for field in result.fields}
    for name, enabled in (
        ("chat_memory_enabled", memory_enabled),
        ("chat_memory_compression_enabled", compression_enabled),
    ):
        assert fields[name].value is enabled and fields[name].kind == "boolean"
        assert not fields[name].nullable and not fields[name].restart_required
    manager.update(update(2, chat_memory_enabled=not memory_enabled))
    saved = admin_store.load()
    assert saved.config.chat_memory_enabled is not memory_enabled
    assert saved.config.chat_memory_compression_enabled is compression_enabled
    manager.update(update(3, chat_memory_compression_enabled=not compression_enabled))
    saved = admin_store.load()
    assert saved.config.chat_memory_enabled is not memory_enabled
    assert saved.config.chat_memory_compression_enabled is not compression_enabled


def test_conflicting_revision_preserves_saved_configuration(admin_store, admin_runtime):
    from agent_bot.settings import SettingsRevisionConflictError

    manager = service(admin_store, admin_runtime)
    manager.update(update(1, chat_llm_temperature=0.4))
    with pytest.raises(SettingsRevisionConflictError):
        manager.update(update(1, chat_llm_temperature=0.7))
    assert admin_store.load().config.chat_llm_temperature == 0.4


def test_static_fields_are_read_only_and_api_rejects_changes(admin_store, admin_runtime):
    """静态配置公开当前值但不可保存，不能通过请求绕过页面只读。"""
    manager = service(admin_store, admin_runtime)
    port = next(field for field in manager.read().fields if field.name == "port")
    assert port.scope == "static" and port.read_only and port.value == 8080
    with pytest.raises(ValidationError):
        manager.update(update(1, port=8765))
    assert admin_store.load().revision == 1


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"made_up_setting": "secret-input"},
        {"chat_ai_base_url": "https://removed.invalid"},
        {"chat_ai_token": "removed-private-token"},
        {"chat_plain_ai_backend": "java"},
        {"chat_agent_backend": "java"},
        {"chat_media_backend": "java"},
        {"chat_python_search_mcp_code": "search"},
        {"chat_naraka_default_role_id": "**********"},
        {"chat_llm_temperature": -1},
        {"onebot_v11_access_token": None},
    ],
)
def test_invalid_patch_does_not_write(admin_store, admin_runtime, values):
    with pytest.raises(ValueError):
        service(admin_store, admin_runtime).update(update(1, **values))
    assert admin_store.load().revision == 1


def test_request_error_hides_input(admin_store, admin_runtime):
    with pytest.raises(ValidationError) as failure:
        update(1, made_up_setting="private-sensitive-input")
    assert "private-sensitive-input" not in str(failure.value)


@pytest.mark.parametrize("field,other", [
    ("chat_greeting_time_range", "chat_auto_speak_time_range"),
    ("chat_auto_speak_time_range", "chat_greeting_time_range"),
])
def test_active_time_ranges_save_independently(admin_store, admin_runtime, field, other):
    """分别保存、重新读取和清空时段，不能覆盖另一行为的时段。"""
    manager = service(admin_store, admin_runtime)
    manager.update(update(1, **{other: "09:00-18:00"}))
    manager.update(update(2, **{field: "22:00-06:00"}))
    loaded = admin_store.load().config
    assert getattr(loaded, field) == "22:00-06:00"
    assert getattr(loaded, other) == "09:00-18:00"
    manager.update(update(3, **{field: ""}))
    loaded = admin_store.load().config
    assert getattr(loaded, field) == ""
    assert getattr(loaded, other) == "09:00-18:00"
