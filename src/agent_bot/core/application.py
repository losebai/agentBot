"""宿主持有公共运行时、配置刷新和任务生产者，插件仅借用资源。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING, Any, Protocol

from agent_bot.bootstrap import database_params, load_bootstrap_config
from agent_bot.config import RuntimeConfig
from agent_bot.core.lifecycle import RuntimeLeaseGate, settings_refresh_loop, start_background_task
from agent_bot.core.runtime import CoreRuntimeState, build_core_state, close_core_state
from agent_bot.database_pool import MySqlConnectionPool, create_database_pool
from agent_bot.integrations.tagged_memory_store import TaggedMemoryStore
from agent_bot.integrations.workflow_store import WorkflowStore
from agent_bot.jobs.runner import AiJobRunner
from agent_bot.knowledge.store import KnowledgeStore
from agent_bot.media.config import MediaConfig
from agent_bot.media.resources import MediaResources
from agent_bot.memory.cron import next_cron_minute
from agent_bot.runtime_fields import RESTART_REQUIRED_FIELDS
from agent_bot.runtime_reload import SettingsReloader
from agent_bot.settings import (
    DatabaseParams,
    SettingsStore,
    VersionedSettings,
    runtime_config_to_plain_values,
)

if TYPE_CHECKING:
    from fastapi import FastAPI
    from nonebot.drivers import Driver

    from agent_bot.agent.tools.chat import ChatToolBridge
    from agent_bot.dsh.proposal_client import DshProposalTool
    from agent_bot.plugins.comfy.plugin import ComfyResources
    from agent_bot.plugins.gpt_sovits.plugin import GptSoVitsResources
    from agent_bot.plugins.manager import PluginManager


class RuntimeRefreshParticipant(Protocol):
    """渠道刷新边界只交换快照，公共核心不依赖具体渠道类型。"""

    @property
    def state(self) -> Any:
        """返回当前渠道快照，供刷新失败时恢复。"""
        ...

    async def pause(self) -> None:
        """暂停需要随配置切换的后台生产者。"""
        ...

    def build(self, config: RuntimeConfig, core_state: CoreRuntimeState) -> Any:
        """构建借用候选公共客户端的渠道快照。"""
        ...

    def publish(self, state: Any) -> None:
        """发布或恢复渠道快照。"""
        ...

    async def close(self, state: Any) -> None:
        """仅释放渠道自己的快照资源。"""
        ...

    async def resume(self) -> None:
        """恢复当前有效快照的生产者。"""
        ...


def effective_runtime_config(
    candidate: RuntimeConfig,
    current: RuntimeConfig,
) -> tuple[RuntimeConfig, frozenset[str]]:
    """运行值热更新时保留连接和插件选择的当前进程值。"""
    pending = frozenset(
        name
        for name in RESTART_REQUIRED_FIELDS
        if getattr(candidate, name) != getattr(current, name)
    )
    values = runtime_config_to_plain_values(candidate)
    values.update({name: getattr(current, name) for name in pending})
    return RuntimeConfig.model_validate(values), pending


async def close_actions(actions: Sequence[Callable[[], Awaitable[None]]]) -> None:
    """逐项关闭所有资源，最后报告首个失败，取消也不能跳过其他释放。"""
    failure = None
    for action in actions:
        try:
            await action()
        except BaseException as error:
            if failure is None:
                failure = error
    if failure is not None:
        raise failure


class ApplicationRuntime:
    """公共服务独立于平台运行，一次租约保护整组快照的原子切换。"""

    def __init__(
        self,
        stored: VersionedSettings,
        *,
        database: DatabaseParams | None = None,
        database_pool: MySqlConnectionPool | None = None,
        media_resources: MediaResources | None = None,
    ) -> None:
        """构造只建立无连接对象，HTTP 快照由异步启动创建。"""
        self._config = stored.config
        self.database_params = database or database_params(load_bootstrap_config())
        self.database_pool = database_pool or create_database_pool(
            self.database_params,
            max_size=stored.config.chat_db_pool_size,
            acquire_timeout_seconds=stored.config.chat_db_timeout_seconds,
            connect_timeout_seconds=stored.config.chat_db_timeout_seconds,
            read_timeout_seconds=stored.config.chat_db_timeout_seconds,
            write_timeout_seconds=stored.config.chat_db_timeout_seconds,
        )
        self.settings_store = SettingsStore(
            self.database_params, connect=self.database_pool.connect, static_config=stored.config
        )
        self.media_resources = media_resources or MediaResources(
            MediaConfig.from_environment(),
            self.database_params,
            connect=self.database_pool.connect,
        )
        self.workflow_store = WorkflowStore(
            self.database_params, connect=self.database_pool.connect
        )
        self.gate = RuntimeLeaseGate()
        # 存储按进程复用，构造不访问数据库；QQ 插件关闭时管理知识仍可使用。
        self.knowledge_store = KnowledgeStore(
            self.database_params, connect=self.database_pool.connect
        )
        self.tagged_memory_store = TaggedMemoryStore(
            self.database_params,
            connect=self.database_pool.connect,
            secret=stored.config.chat_session_secret.get_secret_value(),
        )
        self._state: CoreRuntimeState | None = None
        self._bridge: ChatToolBridge | None = None
        self.dsh_tools: DshProposalTool | None = None

        # 插件独立持有此服务，工具提供者在每次调用读取当前值。
        self.bilibili_service = None
        self.sticker_service = None
        self.comfy_plugin = None
        self.gpt_sovits_plugin = None
        self.standalone_plugin_id: str | None = None
        self._participant: RuntimeRefreshParticipant | None = None
        self._started = False
        self._closed = False
        self._stop_task: asyncio.Task[None] | None = None
        self._refresh_task = None
        self._job_task = None
        self._person_profile_task: asyncio.Task[None] | None = None
        self._autonomy_task: asyncio.Task[None] | None = None
        # 桌面壳拥有独立智能体进程时禁用本进程循环；普通命令行部署保留内置调度。
        self.autonomy_enabled = True
        self._reloader = SettingsReloader(
            self.settings_store, initial_revision=stored.revision, apply=self._apply_settings
        )
        self.job_runner = AiJobRunner(
            config_provider=lambda: self.config,
            client_provider=lambda: self.state.ai_client,
            runtime_lease=self.lease,
        )

    @property
    def config(self) -> RuntimeConfig:
        """启动前提供配置，运行时提供最新有效快照。"""
        return self._state.config if self._state is not None else self._config

    @property
    def state(self) -> CoreRuntimeState:
        """服务必须完成启动后访问，不静默构造第二份客户端。"""
        if self._state is None:
            raise RuntimeError("公共运行时尚未启动")
        return self._state

    @property
    def revision(self) -> int:
        """已处理版本与需重启字段分别报告。"""
        return self._reloader.revision

    def lease(
        self, *, wait: bool = True, read_only: bool = False,
    ) -> AbstractAsyncContextManager[None]:
        """数据库观察可在排空时读取，执行请求必须等待完整快照切换。"""
        return self.gate.lease(wait=wait, read_only=read_only)

    def bind_chat_bridge(self, bridge: ChatToolBridge) -> None:
        """平台工具通过显式能力注入，构造新快照时继续使用同一桥。"""
        if self._bridge is not None:
            raise RuntimeError("chat bridge already bound")
        self._bridge = bridge
        if self._state is not None:
            self._state.ai_client.agent_service.tool_runtime.chat_bridge = bridge

    def bind_refresh_participant(self, participant: RuntimeRefreshParticipant) -> None:
        """QQ 适配器提供暂停和快照接口，核心不导入 QQ 消息模块。"""
        if self._participant is not None:
            raise RuntimeError("refresh participant already bound")
        self._participant = participant

    def _build(
        self,
        config: RuntimeConfig,
        *,
        comfy_resources: ComfyResources | None = None,
        gpt_sovits_resources: GptSoVitsResources | None = None,
    ) -> CoreRuntimeState:
        """媒体和存储按进程共享，只有插件借用的调用客户端随配置替换。"""
        from agent_bot.plugins.bilibili.tools import BilibiliTools
        from agent_bot.plugins.stickers.tools import StickerTools

        return build_core_state(
            config,
            database=self.database_params,
            database_pool=self.database_pool,
            media_resources=self.media_resources,
            workflow_store=self.workflow_store,
            comfy_resources=comfy_resources,
            comfy_owner=self.comfy_plugin,
            gpt_sovits_resources=gpt_sovits_resources,
            gpt_sovits_owner=self.gpt_sovits_plugin,
            chat_bridge=self._bridge,
            knowledge_store=self.knowledge_store,
            bilibili_tools=BilibiliTools(
                lambda: self.bilibili_service, lambda: self.config.superusers,
            ),
            sticker_tools=StickerTools(lambda: self.sticker_service),
            dsh_tools=self.dsh_tools,
        )

    def _publish_plugin_resources(self, state: CoreRuntimeState | None) -> None:
        """把当前公共快照的资源代际告知插件，插件继续保留唯一释放权。"""
        if self.gpt_sovits_plugin is not None:
            self.gpt_sovits_plugin.publish_resources(
                state.gpt_sovits_resources if state is not None else None
            )

    async def _build_candidate(self, config: RuntimeConfig) -> CoreRuntimeState:
        """插件先分配本代资源，公共构建失败时立即归还所有未发布资源。"""
        comfy_resources = None
        gpt_sovits_resources = None
        try:
            comfy_resources = (
                self.comfy_plugin.build_resources(config) if self.comfy_plugin is not None else None
            )
            gpt_sovits_resources = (
                self.gpt_sovits_plugin.build_resources(config)
                if self.gpt_sovits_plugin is not None
                else None
            )
            kwargs = {}
            if comfy_resources is not None:
                kwargs["comfy_resources"] = comfy_resources
            if gpt_sovits_resources is not None:
                kwargs["gpt_sovits_resources"] = gpt_sovits_resources
            return self._build(config, **kwargs)
        except BaseException:
            await close_actions(
                [
                    *(
                        [lambda: self.comfy_plugin.release(comfy_resources)]
                        if comfy_resources is not None and self.comfy_plugin is not None
                        else []
                    ),
                    *(
                        [lambda: self.gpt_sovits_plugin.release(gpt_sovits_resources)]
                        if gpt_sovits_resources is not None and self.gpt_sovits_plugin is not None
                        else []
                    ),
                ]
            )
            raise

    async def start(self) -> None:
        """公共媒体先准备，目录和执行能力由各自插件启动。"""
        if self._started:
            return
        if self._closed:
            raise RuntimeError("公共运行时已关闭")
        self._state = await self._build_candidate(self._config)
        await self.media_resources.start()
        self._started = True

    def start_producers(self) -> None:
        """所有插件启动成功后才开启轮询，避免使用部分启动的平台状态。"""
        self._refresh_task = start_background_task(
            self._refresh_task,
            lambda: settings_refresh_loop(lambda: self.config, self._reloader),
            name="agentbot-settings-refresh",
        )
        self._job_task = start_background_task(
            self._job_task, self.job_runner.run, name="agentbot-python-jobs"
        )
        self._person_profile_task = start_background_task(
            self._person_profile_task, self._run_person_profile_schedule,
            name="agentbot-person-profile-cron",
        )
        from agent_bot.autonomy.worker import serve as serve_autonomy

        if self.autonomy_enabled:
            self._autonomy_task = start_background_task(
                self._autonomy_task, serve_autonomy, name="agentbot-autonomy-loop"
            )

    async def _run_person_profile_schedule(self) -> None:
        """每分钟借用当前配置和模型，热更新或停机不会释放在途客户端。"""
        while True:
            now = await next_cron_minute()
            async with self.lease():
                evolution = self.state.ai_client.agent_service.evolution
                await evolution.run_scheduled_person_profile(now)

    async def refresh_once(self) -> bool:
        """管理与离线测试可显式触发同一刷新编排。"""
        return await self._reloader.refresh_once()

    async def _apply_settings(self, stored: VersionedSettings) -> None:
        """排空后同步发布两组快照，先开放新快照再释放旧客户端，失败恢复生产者。"""
        config, _ = effective_runtime_config(stored.config, self.config)
        if config == self.config:
            return
        replacement = await self._build_candidate(config)
        participant = self._participant
        old_core = self.state
        old_qq: Any = participant.state if participant is not None else None
        new_qq = None
        published = False
        try:
            await self.gate.begin_refresh(allow_readers=True)
            if participant is not None:
                await participant.pause()
            await self.gate.wait_until_idle()
            if participant is not None:
                new_qq = participant.build(config, replacement)
                participant.publish(new_qq)
            self._publish_plugin_resources(replacement)
            self._state = replacement
            published = True
        finally:
            try:
                if not published and participant is not None:
                    participant.publish(old_qq)
            finally:
                # 排空与同步发布之间没有让出事件循环；新请求只会借用完整的新快照。
                # 旧客户端关闭可能等待网络收尾，不应继续阻塞管理页或新模型请求。
                await self.gate.end_refresh()
            try:
                if not published:
                    await close_actions(
                        [
                            *([lambda: participant.close(new_qq)] if new_qq is not None else []),
                            lambda: close_core_state(replacement),
                        ]
                    )
                else:
                    await close_actions(
                        [
                            *(
                                [lambda: participant.close(old_qq)]
                                if participant is not None
                                else []
                            ),
                            lambda: close_core_state(old_core),
                        ]
                    )
            finally:
                if participant is not None:
                    await participant.resume()

    async def stop_producers(self) -> None:
        """取消刷新与推理生产者，等待它们释放在途租约。"""
        tasks = [task for task in (
            self._refresh_task, self._job_task, self._autonomy_task, self._person_profile_task
        ) if task is not None]
        self._refresh_task = self._job_task = self._autonomy_task = self._person_profile_task = None
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                raise result

    async def stop(self) -> None:
        """共享唯一清理任务，调用者取消后仍等待释放完成再传播取消。"""
        if self._stop_task is None:
            self._stop_task = asyncio.create_task(self._stop_resources(), name="agentbot-core-stop")
        cancellation = None
        while not self._stop_task.done():
            try:
                await asyncio.shield(self._stop_task)
            except asyncio.CancelledError as error:
                # 取消属于调用者，不能向清理任务传播；否则会遗留目录锁和数据库池。
                cancellation = error
        self._stop_task.result()
        if cancellation is not None:
            raise cancellation

    async def _stop_resources(self) -> None:
        """媒体清理与数据库池最后关闭，部分启动同样必须释放。"""
        self._closed, self._started = True, False
        try:
            await self.stop_producers()
        finally:
            await self.gate.begin_refresh()
            try:
                await self.gate.wait_until_idle()
                state, self._state = self._state, None
                self._publish_plugin_resources(None)
                await close_actions(
                    [
                        *([lambda: close_core_state(state)] if state is not None else []),
                        self.media_resources.aclose,
                        self.database_pool.aclose,
                    ]
                )
            finally:
                await self.gate.end_refresh()

    async def is_ready(self) -> bool:
        """公共就绪不以 QQ 已连接或可选媒体模型可用为条件。"""
        return self._started and not self._closed


def assemble_runtime(
    stored: VersionedSettings,
    driver: Driver,
    app: FastAPI | None = None,
    *, standalone_plugin: str | None = None,
) -> tuple[ApplicationRuntime, PluginManager]:
    """两个入口共享装配，统一回调负责启动失败回收和正常退出。"""
    from agent_bot.bootstrap import validate_onebot_driver
    from agent_bot.plugins.catalog import BUILTIN_PLUGINS
    from agent_bot.plugins.contracts import PluginContext
    from agent_bot.plugins.manager import PluginManager

    if "qqbot" in stored.config.app_enabled_plugins:
        validate_onebot_driver(driver, stored.config)
    runtime = ApplicationRuntime(stored)
    runtime.standalone_plugin_id = standalone_plugin
    plugins = PluginManager(BUILTIN_PLUGINS, stored.config.app_enabled_plugins)
    plugins.prepare(PluginContext(driver, app, runtime))

    async def stop() -> None:
        """先关生产者与渠道，再释放公共客户端和数据库。"""
        await close_actions([runtime.stop_producers, plugins.stop, runtime.stop])

    async def start() -> None:
        """失败和取消都在同一启动编排里回收，成功后才启动公共轮询。"""
        try:
            await runtime.start()
            await plugins.start()
            runtime.start_producers()
        except BaseException:
            try:
                await stop()
            except BaseException:
                pass
            raise

    driver.on_startup(start)
    driver.on_shutdown(stop)
    return runtime, plugins
