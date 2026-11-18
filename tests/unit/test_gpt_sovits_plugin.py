"""离线验证语音插件拥有客户端，QQ 不参与生成、刷新或关闭。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from tests.unit.test_plugin_settings import valid_config

from agent_bot.core.application import ApplicationRuntime
from agent_bot.media.speech import GptSoVitsError
from agent_bot.plugins.gpt_sovits import plugin
from agent_bot.settings import DatabaseParams, VersionedSettings


async def test_speech_plugin_without_qq_owns_refresh_generation_and_draining(monkeypatch):
    """无 QQ 也可生成；刷新归还旧资源，停止立即撤销能力并等租约排空后释放。"""
    clients = [SimpleNamespace(generate=AsyncMock(), aclose=AsyncMock()) for _ in range(2)]
    factory = Mock(side_effect=clients)
    monkeypatch.setattr(plugin, 'GptSoVitsClient', factory)
    config = valid_config(
        app_enabled_plugins=['gpt_sovits'], chat_tts_enabled=True,
        chat_tts_url='http://127.0.0.1:9880/tts',
        chat_tts_reference_audio_path='reference.wav', chat_tts_reference_text='参考文本',
    )
    runtime = ApplicationRuntime(
        VersionedSettings(config, 1),
        database=DatabaseParams('localhost', 3306, 'test', 'test', 'test'),
        database_pool=SimpleNamespace(connect=Mock(side_effect=AssertionError('database')),
                                      aclose=AsyncMock()),
        media_resources=SimpleNamespace(start=AsyncMock(), aclose=AsyncMock(),
            materials=None, store=Mock(), readiness=SimpleNamespace(storage_available=True)),
    )
    speech = plugin.GptSoVitsPlugin()
    speech.prepare(SimpleNamespace(runtime=runtime))
    factory.assert_not_called()
    try:
        await runtime.start()
        tools = runtime.state.ai_client.agent_service.tool_runtime.admin_media_tools
        assert 'tts_generate' not in tools.allowed_tools
        await speech.start()
        assert tools.tts is speech and 'tts_generate' in tools.allowed_tools
        await speech.generate('无需 QQ 的语音')
        clients[0].generate.assert_awaited_once_with('无需 QQ 的语音')
        assert runtime._participant is None

        await runtime._apply_settings(VersionedSettings(
            config.model_copy(update={'chat_tts_speed': 1.5}), 2,
        ))
        clients[0].aclose.assert_awaited_once()
        assert factory.call_args.kwargs['speed_factor'] == 1.5
        await speech.generate('新的语速')
        clients[1].generate.assert_awaited_once_with('新的语速')

        async with runtime.lease():
            stopping = asyncio.create_task(speech.stop())
            await asyncio.sleep(0)
            assert not speech.available and 'tts_generate' not in tools.allowed_tools
            with pytest.raises(GptSoVitsError, match='插件未运行'):
                await speech.generate('不能沿用停止前的服务')
            clients[1].aclose.assert_not_awaited()
        await stopping
        assert not speech._resources
    finally:
        await speech.stop()
        await runtime.stop()
    for client in clients:
        client.aclose.assert_awaited_once()
