"""独立进程验证真实宿主装配，禁止真实 QQ、Redis 和付费模型访问。"""

import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize('enabled,comfy_enabled', [
    (False, False), (True, False), (False, True), (True, True),
], ids=['core-only', 'qq-only', 'comfy-only', 'qq-and-comfy'])
@pytest.mark.parametrize('speech_enabled', [False, True], ids=['no-speech', 'gpt-sovits'])
def test_application_lifecycle_uses_one_core_and_only_enabled_channel(
    tmp_path, enabled, comfy_enabled, speech_enabled,
):
    """临时 SQLite 与无外联 OneBot 验证插件组合、快照共享及退出。"""
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith(("CHAT_", "ONEBOT_", "AGENT_BOT_"))}
    environment.update({
        "CHAT_DB_BACKEND": "sqlite", "CHAT_DB_SQLITE_PATH": str(tmp_path / "bot.sqlite3"),
        "CHAT_QUEUE_BACKEND": "sqlite", "CHAT_QUEUE_SQLITE_PATH": str(tmp_path / "queue.sqlite3"),
        "AGENT_BOT_MEDIA_DIRECTORY": str(tmp_path / "media"),
    })
    code = '''
import asyncio
import sys
from pathlib import Path
import httpx
import nonebot
from agent_bot.admin.config import AdminConfig
from agent_bot.application import create_application
from agent_bot.config import RuntimeConfig
from agent_bot.database import initialize_database
from agent_bot.settings import DatabaseParams, SettingsStore

enabled = sys.argv[1] == "yes"
comfy_enabled = sys.argv[2] == "yes"
speech_enabled = sys.argv[3] == "yes"
selection = ((["qqbot"] if enabled else []) + (["comfy"] if comfy_enabled else [])
             + (["gpt_sovits"] if speech_enabled else []))
config = RuntimeConfig(driver="~fastapi", app_enabled_plugins=selection,
                       chat_local_workflow_enabled=comfy_enabled,
                       chat_mcp_enabled=comfy_enabled or speech_enabled,
                       chat_image_generation_enabled=comfy_enabled,
                       chat_tts_enabled=True, chat_tts_url="http://127.0.0.1:9880/tts",
                       chat_tts_reference_audio_path="reference.wav",
                       chat_tts_reference_text="参考文本",
                       onebot_v11_access_token="offline-onebot-" + "o" * 32,
                       chat_session_secret="offline-session-" + "s" * 32)
Path(".env").write_text("DRIVER=~fastapi\\nONEBOT_V11_ACCESS_TOKEN="
                       + config.onebot_v11_access_token.get_secret_value()
                       + "\\nCHAT_SESSION_SECRET="
                       + config.chat_session_secret.get_secret_value()
                       + "\\nCHAT_MCP_ENABLED=" + str(comfy_enabled or speech_enabled).lower()
                       + "\\n",
                       encoding="utf-8")
params = DatabaseParams(backend="sqlite", sqlite_path="bot.sqlite3")
initialize_database(params)
stored = SettingsStore(params, static_config=config).initialize(config)
app = create_application(stored, AdminConfig(token=""))
speech_requests = []
if speech_enabled:
    from agent_bot.plugins.gpt_sovits import plugin as speech_plugin
    from agent_bot.integrations.gpt_sovits import GptSoVitsClient
    def respond(request):
        import json
        speech_requests.append(json.loads(request.content))
        return httpx.Response(200, content=b"RIFF0000WAVEaudio")
    def speech_client(**kwargs):
        return GptSoVitsClient(**kwargs, transport=httpx.MockTransport(respond))
    speech_plugin.GptSoVitsClient = speech_client

async def check():
    runtime, plugins = app.state.runtime, app.state.plugins
    assert not Path("queue.sqlite3").exists()
    assert not enabled or "agent_bot.plugin.application" in sys.modules
    entered = asyncio.Event()
    early = None
    if enabled:
        from agent_bot.plugin import application as qq
        async def incoming_during_startup():
            from types import SimpleNamespace
            await qq._is_authorized(SimpleNamespace(user_id=10001))
            async with qq._runtime_lease():
                entered.set()
                assert qq.get_runtime_state() is not None
        early = asyncio.create_task(incoming_during_startup())
        await asyncio.sleep(0)
        assert not entered.is_set(), "QQ event entered before shared runtime and queue startup"
    async with app.router.lifespan_context(app):
        if early is not None:
            await asyncio.wait_for(early, timeout=2)
        assert await runtime.is_ready() and await plugins.is_ready()
        assert runtime.state.ai_client.agent_service is not None
        assert runtime.state.ai_client.media_service is not None
        assert (runtime.state.comfy_client is not None) == comfy_enabled
        assert (runtime.state.workflow_service is not None) == comfy_enabled
        adapter = runtime.state.ai_client.agent_service.tool_runtime.admin_media_tools
        assert ("tts_generate" in adapter.allowed_tools) == speech_enabled
        assert (runtime.state.tts_client is not None) == speech_enabled
        if speech_enabled:
            from agent_bot.agent.contracts import ToolCall
            from agent_bot.media.contracts import MediaOwner, MediaScope
            speech = plugins.running_plugin("gpt_sovits")
            assert speech is runtime.gpt_sovits_plugin
            assert adapter.tts is speech and speech.available
            old_client = speech.client
            scope = MediaScope(owner=MediaOwner(entry="admin", session_id="speech"),
                               execution_id="a" * 32, execution_kind="agent")
            result = await adapter.bind(scope, (), model="model:1").call(ToolCall(
                call_id="speech", name="tts_generate", arguments={"text": "独立生成语音"}))
            assert result.attachments[0].mime_type == "audio/wav"
            assert speech_requests[0]["text"] == "独立生成语音"
        else:
            assert "agent_bot.integrations.gpt_sovits" not in sys.modules
        if enabled:
            from agent_bot.plugin import application as qq
            assert qq.get_runtime_state().ai_client is runtime.state.ai_client
            assert not qq.get_runtime_state().owns_core
            assert not hasattr(qq.get_runtime_state(), "tts_client")
            assert qq._gpt_sovits_service() is (speech if speech_enabled else None)
            assert qq._database_pool is runtime.database_pool
            assert qq.get_runtime_state().comfy_client is runtime.state.comfy_client
            assert qq.get_runtime_state().workflow_service is runtime.state.workflow_service
            assert qq._settings_refresh_task is None and qq._ai_job_runner_task is None
            assert qq.conversation_queue.running and qq.image_queue.running
            executor = runtime.state.ai_client.job_service.agent_executor
            assert executor.context_factory is not None and executor.completion_handler is not None
        else:
            assert "agent_bot.plugin.application" not in sys.modules
            assert not Path("queue.sqlite3").exists()
            assert not nonebot.get_driver()._adapters
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://offline.test") as client:
            assert (await client.get("/health/ready")).status_code == 200
            items = (await client.get("/api/v1/plugins")).json()
            plugin_info = {item['id']: item for item in items}
            info = plugin_info['qqbot']
            assert info["enabled"] == enabled
            assert info["status"] == ("running" if enabled else "disabled")
            assert plugin_info['comfy']['enabled'] == comfy_enabled
            assert plugin_info['gpt_sovits']['status'] == (
                "running" if speech_enabled else "disabled")
            workflows = await client.get('/api/v1/workflows')
            assert workflows.status_code == (200 if comfy_enabled else 503)
            assert (await client.get("/api/v1/bots")).json() == []
            response = await client.patch("/api/v1/settings", json={
                "expected_revision": stored.revision,
                "values": {"app_enabled_plugins": (["comfy"] if comfy_enabled else [])
                           + (["gpt_sovits"] if speech_enabled else [])
                           + ([] if enabled else ["qqbot"]),
                           "chat_tts_speed": 1.5,
                           "chat_system_prompt": "offline new prompt"}})
            assert response.status_code == 200, response.text
            await runtime.refresh_once()
            assert runtime.config.app_enabled_plugins == config.app_enabled_plugins
            assert runtime.config.chat_system_prompt == "offline new prompt"
            if speech_enabled:
                assert speech.client is not old_client and old_client._http.is_closed
                await speech.generate("刷新后的语音")
                assert speech_requests[-1]["speed_factor"] == 1.5
            assert next(item for item in (await client.get("/api/v1/plugins")).json()
                        if item['id'] == 'qqbot')["restart_required"]
            if enabled:
                assert qq.get_runtime_state().ai_client is runtime.state.ai_client
                assert qq.conversation_queue.running
                refreshed = runtime.state.ai_client.job_service.agent_executor
                assert refreshed is not executor
                assert refreshed.context_factory is not None
                assert refreshed.completion_handler is not None
    assert not await runtime.is_ready()
    assert runtime._refresh_task is None and runtime._job_task is None
    if speech_enabled:
        assert not speech.available
        assert not speech._resources

asyncio.run(check())
'''
    result = subprocess.run([sys.executable, "-c", code, "yes" if enabled else "no",
                             "yes" if comfy_enabled else "no", "yes" if speech_enabled else "no"],
                            cwd=tmp_path, env=environment, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
