"""装配统一包中的 NoneBot 机器人、管理 API 和静态界面。"""

import os
from pathlib import Path

import nonebot
from fastapi import FastAPI

from agent_bot.admin.application_runtime import ApplicationRuntimeProvider
from agent_bot.admin.config import AdminConfig
from agent_bot.admin.models import STARTUP_SETTING_NAMES
from agent_bot.admin.routes import install_admin
from agent_bot.bootstrap import (
    inject_runtime_config,
    nonebot_init_kwargs,
    scrub_runtime_environment,
)
from agent_bot.core.application import assemble_runtime
from agent_bot.napcat.supervisor import NapCatAccountManager, NapCatSupervisor
from agent_bot.settings import VersionedSettings
from agent_bot.startup_settings import StartupSettingsStore


def create_application(
    stored: VersionedSettings, admin: AdminConfig, *,
    napcat: NapCatSupervisor | NapCatAccountManager | None = None,
    standalone_plugin: str | None = None,
) -> FastAPI:
    """Web 装配 QQ 连接管理；独立进程固定插件选择，桌面注入所属托管上下文。"""
    if standalone_plugin is not None:
        from agent_bot.plugins.catalog import BUILTIN_PLUGIN_IDS

        if standalone_plugin not in BUILTIN_PLUGIN_IDS:
            raise ValueError('unknown standalone plugin ID')
        stored = VersionedSettings(stored.config.model_copy(update={
            'app_enabled_plugins': [standalone_plugin],
        }), stored.revision)
    if "fastapi" not in stored.config.driver:
        raise ValueError("taobot management requires the FastAPI driver")
    # 环境字段随后为 NoneBot 安全清理，文件编辑能力须先捕获覆盖关系，防止虚假开放编辑。
    # 原生字段仍需参与只读快照；HTTP 写权限由 SettingsService 单独拒绝。
    startup = StartupSettingsStore(Path.cwd(), STARTUP_SETTING_NAMES)
    scrub_runtime_environment()
    nonebot.init(_env_file=(os.devnull,), **nonebot_init_kwargs(stored.config))
    driver = nonebot.get_driver()
    inject_runtime_config(driver.config, stored.config, revision=stored.revision)
    app = driver.server_app
    if not isinstance(app, FastAPI):
        raise ValueError("taobot management requires a FastAPI application")
    # 普通 Web 只管理账号配置；进程操作仍要求桌面注入实际后端地址。
    if napcat is None and "qqbot" in stored.config.app_enabled_plugins:
        napcat = NapCatAccountManager(Path.cwd(), stored.config)
    app.state.napcat = napcat
    if napcat is not None and hasattr(napcat, "connection_settings"):
        napcat.startup = startup
    if standalone_plugin is None:
        runtime, plugins = assemble_runtime(stored, driver, app)
    else:
        runtime, plugins = assemble_runtime(
            stored, driver, app, standalone_plugin=standalone_plugin,
        )
    app.state.runtime, app.state.plugins = runtime, plugins
    install_admin(
        app, runtime.settings_store,
        ApplicationRuntimeProvider(runtime, plugins, startup_settings_store=startup), admin,
    )
    from agent_bot.static import install_static

    # DSH API 与页面入口都使用独立环境开关，独立运行的业务插件不加载集成。
    admin_token = admin.token.get_secret_value()
    dsh_review_enabled = False
    if standalone_plugin is None:
        from agent_bot.dsh.proposal_client import DshProposalTool
        from agent_bot.dsh.routes import install_dsh_api

        state_path = Path.cwd() / "runtime" / "dsh" / "proposals.json"
        inbox = install_dsh_api(app, admin_token=admin_token, state_path=state_path)
        if inbox is not None and admin_token:
            runtime.dsh_tools = DshProposalTool(inbox)
            dsh_review_enabled = True
    install_static(
        app, dsh_embed_password_required=standalone_plugin is None and bool(admin_token),
        dsh_review_enabled=dsh_review_enabled,
    )
    return app
