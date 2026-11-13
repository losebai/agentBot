"""真实 Agent 图、配置工具和任务租约的离线联调，不连接 QQ 或外部模型。"""

import json

# ruff: noqa: F811 -- 从现有夹具模块导入后由 pytest 按参数名注入。
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.agent.conftest import agent_database, agent_params, seeded_model  # noqa: F401
from tests.jobs.test_store import create, scope

from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.contracts import (
    AgentCreate,
    McpCreate,
    ModelEvent,
    ModelTurn,
    ToolCall,
    ToolDefinition,
    ToolResult,
)
from agent_bot.agent.records import AgentRunStore
from agent_bot.agent.service import AgentService
from agent_bot.agent.tools.runtime import ToolRuntime
from agent_bot.ai.credentials import CredentialResolver
from agent_bot.config import RuntimeConfig
from agent_bot.jobs.executor import JobAgentExecutor
from agent_bot.jobs.service import JobService
from agent_bot.settings import DatabaseParams, VersionedSettings


class MemorySettings:
    """仅替换配置持久层，配置验证、版本和工具权限使用生产代码。"""

    params = DatabaseParams(backend="sqlite", sqlite_path=":memory:")

    def __init__(self):
        """提供虚拟密钥和主人，绝不读取开发者环境文件。"""
        self.stored = VersionedSettings(RuntimeConfig(
            onebot_v11_access_token="o" * 32, chat_session_secret="s" * 32,
            chat_mcp_enabled=True, chat_job_enabled=True, superusers={"10002"},
            chat_allowed_users={"10002"},
            chat_agent_max_steps=2,
        ), 1)

    def load(self):
        """返回当前权威版本供每个工具边界重新核对。"""
        return self.stored

    def connect(self, **kwargs):
        """配置持久层不承担目录读取，本组测试意外访问数据库时立即失败。"""
        raise AssertionError("memory settings have no database connection")

    def save(self, values, *, expected_revision):
        """真实配置服务已校验版本及完整候选，此处只持有离线保存值。"""
        assert expected_revision == self.stored.revision
        self.stored = VersionedSettings(
            self.stored.config.model_copy(update=values), expected_revision + 1,
        )
        return self.stored


class EmptyConnector:
    """保持工具运行时原装配路径，但不进行远程发现。"""

    @asynccontextmanager
    async def open(self, servers, **kwargs):
        """测试任务未关联 MCP，不能意外建立连接。"""
        assert not servers
        yield SimpleNamespace(tools=(), warnings=())


class ConfigProvider:
    """模拟先查询配置版本，再提交稀疏更新，最后根据真实回执回答。"""

    def __init__(self, before_update=None):
        """允许在工具发现后、实际副作用前注入撤权或暂停。"""
        self.calls = []
        self.before_update = before_update

    def validate_options(self, options):
        """离线模型接受生产选项验证端口。"""

    async def stream_turn(self, call):
        """所有请求通过生产 Agent 引擎，回执正文由真实配置工具生成。"""
        self.calls.append(call)
        count = len(self.calls)
        if count == 1:
            tool = ToolCall(call_id="read", name="bot_config_get", arguments={
                "names": ["chat_auto_mention_enabled"],
            })
        elif count == 2:
            if self.before_update:
                await self.before_update()
            tool = ToolCall(call_id="write", name="bot_config_update", arguments={
                "expected_revision": 1, "values": {"chat_auto_mention_enabled": False},
            })
        else:
            yield ModelEvent(kind="text_delta", delta="已核对执行回执")
            yield ModelEvent(kind="turn_end", turn=ModelTurn(
                content="已核对执行回执", model="fake",
            ))
            return
        yield ModelEvent(kind="turn_end", turn=ModelTurn(model="fake", calls=(tool,)))


async def prepare(agent_database, agent_params, seeded_model, job_store, job_clock,
                  before_update=None, *, scene="group", mention_target_id="10002",
                  role_snapshot="创建时角色与人格快照"):
    """装配真实工具循环及持久投递目标，定时任务沿用角色已授权的工具。"""
    catalog = AgentCatalog(agent_params, connect=agent_database.connect)
    preset = await catalog.create_agent(AgentCreate(
        code="timed", name="定时角色", model_id=seeded_model[2].id,
        system_prompt="当前角色",
        tools=("bot_config_get", "bot_config_update", "mention_member"), enabled=True,
    ))
    settings, provider = MemorySettings(), ConfigProvider(before_update)
    records = AgentRunStore(agent_params, connect=agent_database.connect)
    agent = AgentService(catalog, records, CredentialResolver(), {"openai-chat": provider},
                         ToolRuntime(EmptyConnector()), maximum_tool_calls=2)
    job = await job_store.create(scope(
        agent_code=preset.code, model=seeded_model[2].reference,
        system_prompt=role_snapshot,
        scene=scene, group_id="10003" if scene == "group" else None,
        execution_context={
            "tools": ["bot_config_get", "bot_config_update", "mention_member"], "mcp_tools": {},
            "delivery": {"mention_target_id": mention_target_id},
        },
    ), create(prompt="查询当前配置后关闭自动识别代发@指令"))
    job_clock[0] += timedelta(seconds=2)
    legacy = SimpleNamespace(complete=AsyncMock())
    service = JobService(job_store, legacy, JobAgentExecutor(agent, job_store, settings))
    return job, service, settings, provider, agent, legacy


@pytest.mark.parametrize("scene,target", [
    ("group", "10002"), ("group", "10004"), ("group", None), ("private", None),
])
async def test_due_agent_executes_configuration_tools_with_persisted_delivery_plan(
    agent_database, agent_params, seeded_model, job_store, job_clock, scene, target,
):
    """工具和收尾轮保留投递计划，收件人不改变原身份，授权工具不再被定时名单裁剪。"""
    job, service, settings, provider, agent, legacy = await prepare(
        agent_database, agent_params, seeded_model, job_store, job_clock,
        scene=scene, mention_target_id=target,
    )
    await service.run_due()
    result = await job_store.get(scope(), job.id)
    assert result.status == "SUCCEEDED" and result.result == "已核对执行回执", result
    assert settings.load().config.chat_auto_mention_enabled is False
    assert settings.load().revision == 2
    assert provider.calls[0].messages[0].text.startswith("创建时角色与人格快照")
    assert len(provider.calls) == 3
    assert {tool.name for tool in provider.calls[0].tools} == {
        "bot_config_get", "bot_config_update", "mention_member",
    }
    assert provider.calls[-1].final_only and not provider.calls[-1].tools
    for call in provider.calls:
        system = call.messages[0]
        assert system.role == "system" and system.text.startswith("创建时角色与人格快照")
        assert "[定时任务投递说明]" in system.text and "尚未实际发送" in system.text
        assert "其他工具确实失败时仍须根据真实回执说明" in system.text
        assert next(message.text for message in call.messages if message.role == "user") == (
            "查询当前配置后关闭自动识别代发@指令"
        )
        if scene == "group" and target is not None:
            assert f"群 10003 的原生 @ 目标 QQ {target}" in system.text
            assert "宿主会在发送第一段正文时自动附加" in system.text
            assert "不要另行通知任务创建人" in system.text
            if target != "10002":
                assert "原生 @ 目标 QQ 10002" not in system.text
        elif scene == "group":
            assert "只发送群正文，不附加原生 @" in system.text
            assert "不另行通知任务创建人" in system.text
            assert "原生 @ 目标 QQ" not in system.text
        else:
            assert "原发起人的私聊会话" in system.text
            assert "不附加创建成功或执行状态通知" in system.text
            assert "原生 @ 目标 QQ" not in system.text
    assert result.sender_id == "10002" and result.mention_target_id == target
    run = (await agent.records.list_runs()).items[0]
    assert run.session_id == "session-1" and run.request_id == f"ai-job-{job.id}"
    assert run.entry == "qq" and agent.active == 0
    legacy.complete.assert_not_awaited()
    pending = await job_store.pending_results("10001")
    assert len(pending) == 1 and pending[0].mention_target_id == target


async def test_delivery_context_does_not_reduce_saved_role_budget(
    agent_database, agent_params, seeded_model, job_store, job_clock,
):
    """已合法保存的最大长度角色也能携带投递说明，通过真实工具循环与收尾。"""
    role = "角" * 32000
    job, service, _settings, provider, _agent, _legacy = await prepare(
        agent_database, agent_params, seeded_model, job_store, job_clock, role_snapshot=role,
    )
    await service.run_due()
    assert (await job_store.get(scope(), job.id)).status == "SUCCEEDED"
    assert len(provider.calls) == 3
    for call in provider.calls:
        assert call.messages[0].text.startswith(role + "\n\n[定时任务投递说明]")


@pytest.mark.parametrize("change", ["owner", "pause", "cancel", "role", "lease"])
async def test_waiting_permissions_are_checked_again_before_side_effect(
    agent_database, agent_params, seeded_model, job_store, job_clock, change,
):
    """已发现的工具也不能越过等待期间的主人撤权、宿主暂停或任务取消。"""
    async def revoke():
        """模拟模型思考期间配置发生变化，不触及本机真实数据库。"""
        if change == "owner":
            settings.stored = VersionedSettings(settings.load().config.model_copy(
                update={"superusers": set()},
            ), 1)
        elif change == "pause":
            settings.stored = VersionedSettings(settings.load().config.model_copy(
                update={"chat_active_actions_paused": True},
            ), 1)
        elif change == "cancel":
            await job_store.cancel(scope(), job.id)
        elif change == "lease":
            job_clock[0] += timedelta(minutes=7)
        else:
            with agent_database.lock:
                agent_database.connection.execute(
                    "UPDATE agent_bot_agent SET tools='[]',revision=revision+1 WHERE code='timed'",
                )
                agent_database.connection.commit()

    job, service, settings, provider, agent, legacy = await prepare(
        agent_database, agent_params, seeded_model, job_store, job_clock, revoke,
    )
    await service.run_due()
    assert settings.load().config.chat_auto_mention_enabled is True
    assert agent.active == 0
    legacy.complete.assert_not_awaited()
    if change == "owner":
        receipt = next(message for message in provider.calls[-1].messages
                       if message.tool_result and message.tool_result.call_id == "write")
        assert json.loads(receipt.tool_result.content)["code"] == "FORBIDDEN"
    elif change == "cancel":
        assert (await job_store.get(scope(), job.id)).status == "CANCELLED"
    else:
        assert (await job_store.get(scope(), job.id)).status in {"FAILED", "RUNNING"}


@pytest.mark.parametrize("revoke_remote", [False, True])
async def test_remote_allowlist_is_intersected_and_live_changes_stop_calls(
    agent_database, agent_params, seeded_model, job_store, job_clock, revoke_remote,
):
    """创建时仅授权lookup，当前扩成星号不扩大旧任务；连接后变更目录立即拒绝。"""
    job, service, settings, _provider, agent, _legacy = await prepare(
        agent_database, agent_params, seeded_model, job_store, job_clock,
    )
    server = await agent.catalog.create_mcp(McpCreate(
        code="search", name="离线服务", endpoint="https://offline.invalid/mcp",
        allowed_tools=("*",), enabled=True,
    ))
    with agent_database.lock:
        agent_database.connection.execute(
            "INSERT INTO agent_bot_agent_mcp(agent_id,mcp_id) VALUES (1,?)", (server.id,),
        )
        agent_database.connection.commit()
    # 测试直接调整离线任务持久授权，以验证重启后从数据库恢复而不是闭包传递。
    await job_store.cancel(scope(), job.id)
    job = await job_store.create(scope(
        request="remote", agent_code="timed", model=seeded_model[2].reference,
        execution_context={"tools": [], "mcp_tools": {"search": ["lookup"]}},
    ), create())
    job_clock[0] += timedelta(seconds=2)
    called, opened = [], []

    class Connector:
        """只替换网络发现与传输，按执行器收紧后的服务白名单产生工具定义。"""

        @asynccontextmanager
        async def open(self, servers, **kwargs):
            """当前目录星号必须被创建时白名单收紧。"""
            opened.extend(servers)
            definitions = tuple(ToolDefinition(name=name, source="mcp",
                                              input_schema={"type": "object"})
                                for name in servers[0].allowed_tools)
            yield SimpleNamespace(tools=definitions, warnings=(), call=self.call)

        async def call(self, value):
            """记录真实到达传输边界的调用。"""
            called.append(value.name)
            return ToolResult(call_id=value.call_id, name=value.name, content="远程结果")

    class Provider(ConfigProvider):
        """只选择lookup，目录撤权发生在发现与执行之间。"""

        async def stream_turn(self, value):
            """无网络模型事件，保留真正工具调用协议。"""
            self.calls.append(value)
            if not value.final_only:
                if revoke_remote:
                    with agent_database.lock:
                        agent_database.connection.execute(
                            "UPDATE agent_bot_mcp SET allowed_tools='[]',revision=revision+1",
                        )
                        agent_database.connection.commit()
                yield ModelEvent(kind="turn_end", turn=ModelTurn(model="fake", calls=(
                    ToolCall(call_id="remote", name="lookup", arguments={}),
                )))
            else:
                yield ModelEvent(kind="text_delta", delta="已执行")
                yield ModelEvent(kind="turn_end", turn=ModelTurn(model="fake", content="已执行"))

    agent.tool_runtime.connector = Connector()
    agent.providers["openai-chat"] = Provider()
    settings.stored = VersionedSettings(settings.load().config.model_copy(
        update={"chat_agent_max_steps": 1},
    ), 1)
    await service.run_due()
    assert opened[0].allowed_tools == ("lookup",)
    assert called == ([] if revoke_remote else ["lookup"])
    assert (await job_store.get(scope(), job.id)).status == (
        "FAILED" if revoke_remote else "SUCCEEDED")
