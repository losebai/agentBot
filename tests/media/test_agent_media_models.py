"""通用媒体工具的 Agent 模型绑定、权限、QQ 持久回执和投递验证。"""

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_bot.agent.contracts import (
    AgentCreate,
    AgentRequest,
    ExecutionAuthority,
    ModelEvent,
    ModelTurn,
    ToolCall,
)
from agent_bot.agent.errors import AgentError
from agent_bot.agent.tools.media import AdminMediaTools
from agent_bot.ai.contracts import ModelCreate, ModelMediaCapabilities, ProviderCreate
from agent_bot.integrations.onebot.queue_processor import ConversationQueueProcessor
from agent_bot.integrations.onebot.tooling import ChatToolSessionManager
from agent_bot.media.contracts import MediaOwner, MediaScope
from agent_bot.services.chat_tools import ChatToolContext, ChatToolError, build_chat_tool_registry
from agent_bot.services.conversation_queue import ConversationJob, ConversationResult
from agent_bot.services.tool_operations import ImageTaskEffect
from media.test_agent_artifacts import build_agent
from media.test_direct_image_tool import runtime_config
from media.test_generation_service import build
from media.test_validation import response


class AudioAgentProvider:
    """聊天模型只请求朗读，生成网络由共享媒体服务处理。"""

    def __init__(self):
        """记录聊天模型身份，确保专用媒体模型不会替换聊天模型。"""
        self.models = []

    def validate_options(self, options):
        """离线模型接受默认参数。"""

    async def stream_turn(self, call):
        """首轮生成音频，次轮保留聊天模型完成回复。"""
        self.models.append(call.resolved.model.id)
        if len(self.models) == 1:
            yield ModelEvent(kind="turn_end", turn=ModelTurn(model="chat", calls=(ToolCall(
                call_id="audio-1", name="audio_generate",
                arguments={"text": "你好", "voice": "speaker-1"},
            ),)))
        else:
            yield ModelEvent(kind="text_delta", delta="已生成语音")
            yield ModelEvent(kind="turn_end", turn=ModelTurn(model="chat", content="已生成语音"))


@pytest.mark.parametrize("protocol", ["openai-chat", "mossapi"])
async def test_named_agent_binds_audio_model_and_owned_attachment(
    media_model, media_database, agent_params, tmp_path, protocol,
):
    """真实 Agent 与媒体用例只替换网络，两种供应商均使用角色的独立语音模型。"""
    generation, resources, upstream, _ = await build(
        media_model, media_database, agent_params, tmp_path,
    )
    catalog = media_model[0]
    provider = await catalog.create_provider(ProviderCreate(
        name="speech", protocol=protocol, base_url="https://speech.invalid/v1", enabled=True,
        credential="offline-key",
    ))
    audio = await catalog.create_model(ModelCreate(
        provider_id=provider.id, upstream_model="speech-only", enabled=True,
        media=ModelMediaCapabilities(audio_chat_enabled=True),
    ))
    text = await catalog.create_model(ModelCreate(
        provider_id=media_model[1].id, upstream_model="text-only", enabled=True,
    ))
    upstream.generate.return_value = response(b"\x00\x01", "audio/pcm", "AUDIO")
    adapter = AdminMediaTools(
        runtime_config(chat_tts_enabled=True, chat_tts_response_format="pcm"),
        None, None, resources.store, resources=resources, image_service=generation,
    )
    chat = AudioAgentProvider()
    service = build_agent(media_database, agent_params, resources.store, adapter, chat)
    try:
        agent = await service.catalog.create_agent(AgentCreate(
            code="speaker", name="朗读角色", model_id=text.id, image_model_id=media_model[2].id,
            audio_model_id=audio.id, tools=("audio_generate",), enabled=True,
        ))
        assert agent.audio_model_id == audio.id and agent.image_model_id == media_model[2].id
        result = await service.complete(
            AgentRequest(agent_code="speaker", session_id="s", request_id="speech", prompt="朗读"),
            ExecutionAuthority(entry="admin", allowed_tools=("audio_generate",)),
        )
        request, resolved, _ = upstream.generate.await_args.args
        assert request.model == audio.reference and request.audio_mode == "speech"
        assert request.messages[-1].content == "你好" and request.voice == "speaker-1"
        assert resolved.provider.protocol == protocol
        assert chat.models == [text.id, text.id]
        assert result.attachments[0].mime_type == "audio/pcm"
        stored_attachments = (await service.records.get_run(result.execution_id)).attachments
        assert stored_attachments == result.attachments
    finally:
        await resources.aclose()


@pytest.mark.parametrize("name,arguments,code", [
    ("image_generate", {"prompt": "猫", "start_reply": "开始画猫"}, "AGENT_IMAGE_MODEL_REQUIRED"),
    ("audio_generate", {"text": "你好", "voice": "alloy"}, "AGENT_AUDIO_MODEL_REQUIRED"),
])
async def test_missing_model_rejects_before_generation(name, arguments, code):
    """未选专用模型时明确拒绝，工具参数也不能自行注入模型或供应商。"""
    media = SimpleNamespace(generate=AsyncMock())
    adapter = AdminMediaTools(runtime_config(
        chat_tts_enabled=True, chat_image_generation_enabled=True,
    ), None, None, None, image_service=media)
    scope = MediaScope(owner=MediaOwner(entry="admin", session_id="s"),
                       execution_id="a" * 32, execution_kind="agent")
    session = adapter.bind(scope, (), model=None, audio_model=None)
    with pytest.raises(AgentError, match="AGENT_TOOL_ARGUMENTS_INVALID"):
        await session.call(ToolCall(call_id="injected", name=name,
                                    arguments={**arguments, "model": "model:99"}))
    with pytest.raises(AgentError, match=code):
        await session.call(ToolCall(call_id="missing", name=name, arguments=arguments))
    media.generate.assert_not_called()


def queue_processor(config, media, submit):
    """仅替换持久队列提交与 QQ 发送边界，不连接真实平台。"""
    return ConversationQueueProcessor(
        config_provider=lambda: config,
        chat_service_provider=lambda: SimpleNamespace(client=SimpleNamespace(media_service=media)),
        runtime_lease=None, tool_session_provider=None, bot_provider=lambda _: None,
        reply_composer=None, reply_gateway=SimpleNamespace(send_media_bot=AsyncMock()),
        operation_store_provider=lambda: None, image_submitter=submit,
        workflow_service_provider=lambda: None,
    )


@pytest.mark.parametrize("protocol", ["mossapi", "openai-chat"])
async def test_qq_audio_receipt_fixes_model_voice_and_delivery(protocol):
    """重复调用复用回执，语音任务固定模型和音色并投递到原 QQ。"""
    config = runtime_config(chat_tts_enabled=True)
    media = SimpleNamespace(
        catalog=SimpleNamespace(resolve=AsyncMock(return_value=SimpleNamespace(
            provider=SimpleNamespace(protocol=protocol), model=SimpleNamespace(
                media_initialized=True, media=ModelMediaCapabilities(audio_chat_enabled=True),
            ),
        ))),
        generate=AsyncMock(return_value=SimpleNamespace(
            response=response(b"\x00\x01", "audio/pcm", "AUDIO"),
        )),
    )
    submit = AsyncMock()
    queue = queue_processor(config, media, submit)
    parent = ConversationJob(
        job_id="parent", request_id="parent", created_at=time.time(), session_id="qq:1",
        bot_id="90001", scene="private", user_id="12345", prompt="请朗读",
        chat_tools=("audio_generate",),
    )
    operations = SimpleNamespace(begin=AsyncMock(return_value=None), complete=AsyncMock())
    context = ChatToolContext(
        session_id=parent.session_id, user_id=parent.user_id,
        allowed_tools=frozenset({"audio_generate"}), audio_model="model:22",
        operation_store=operations, job_id=parent.job_id, media_validator=queue._validate_media,
        audio_submitter=lambda text, voice, model: queue._submit_audio(parent, text, voice, model),
    )
    arguments = {"text": "你好", "voice": "speaker-1"}
    registry = build_chat_tool_registry()
    receipt = json.loads((await registry.call("audio_generate", arguments, context)).content)
    child = submit.await_args.args[0]
    assert receipt == {"status": "queued", "task_id": child.job_id}
    assert child.media_model == "model:22" and child.media_voice == "speaker-1"
    operations.begin.return_value = ImageTaskEffect(task_id=child.job_id)
    await registry.call("audio_generate", arguments, context)
    submit.assert_awaited_once()
    generated = await queue._generate_media(child)
    request = media.generate.await_args.args[0]
    assert request.model == child.media_model and request.audio_mode == "speech"
    assert request.messages[-1].content == "你好" and request.voice == "speaker-1"
    await queue._deliver_part(child, ConversationResult(kind="MEDIA", media=generated), 0)
    assert queue._reply_gateway.send_media_bot.await_args.kwargs["target_id"] == "12345"
    config.chat_tts_enabled = False
    with pytest.raises(RuntimeError, match="disabled after enqueue"):
        await queue._generate_media(child)
    media.generate.assert_awaited_once()


async def test_invalid_model_does_not_claim_operation():
    """模型预检失败不登记未执行的副作用，也不向队列提交。"""
    operations = SimpleNamespace(begin=AsyncMock(), complete=AsyncMock())
    submit = AsyncMock()
    context = ChatToolContext(
        session_id="s", user_id="12345", allowed_tools=frozenset({"audio_generate"}),
        audio_model="model:22", job_id="parent", operation_store=operations,
        media_validator=AsyncMock(side_effect=AgentError("MEDIA_AUDIO_UNSUPPORTED")),
        audio_submitter=submit,
    )
    with pytest.raises(ChatToolError) as failure:
        await build_chat_tool_registry().call(
            "audio_generate", {"text": "你好", "voice": "alloy"}, context,
        )
    assert failure.value.code == "MEDIA_AUDIO_UNSUPPORTED"
    operations.begin.assert_not_called()
    submit.assert_not_called()


def test_qq_generic_tools_need_no_moss_plugin():
    """关闭无关永劫服务，验证通用生成工具只依赖运行开关和持久队列。"""
    config = runtime_config(chat_tts_enabled=True, chat_image_generation_enabled=True,
                            app_enabled_plugins=["qqbot"])
    manager = ChatToolSessionManager(
        config_provider=lambda: config, store_provider=lambda: object(),
        naraka_service_provider=lambda: None,
        group_member_refresher=lambda _bot, _group: None,
        image_tasks_provider=lambda: object(),
    )
    names = set(manager.available_group_tools())
    assert {"audio_generate", "image_generate"} <= names
    assert not {"moss_tts_generate", "moss_image_generate"} & names
