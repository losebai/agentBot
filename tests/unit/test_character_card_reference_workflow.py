"""角色卡以独立横版画布确定比例，人物三图参考不承担版式约束。"""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_multi_reference_workflow import multi_definition

from agent_bot.services.chat_tools import ChatToolContext, build_chat_tool_registry
from agent_bot.services.workflow_execution import (
    GeneratedWorkflowImage,
    WorkflowExecutionError,
    WorkflowExecutionService,
    WorkflowImageCollector,
    WorkflowImageRequest,
)


def character_card_definition():
    """提供受控空白画布及三张独立角色图，不读取本机实例素材。"""
    definition = multi_definition()
    api = json.loads(definition.api_json)
    for node_id, digest in (("1", "a"), ("24", "b"), ("25", "c"), ("26", "d")):
        api[node_id] = {
            "class_type": "LoadImage",
            "inputs": {"image": "chat-reference/" + digest * 64 + ".png"},
        }
    api["12"]["inputs"].update({
        "resolution": 1152,
        "images.image_1": ["1", 0],
        "images.image_2": ["26", 0],
        "images.image_3": ["24", 0],
        "images.image_4": ["25", 0],
    })
    return replace(
        definition,
        workflow_key="character-card",
        api_json=json.dumps(api),
        description="当前角色的16:9角色卡，允许六表情、三视图与标题文字。",
        additional_positive_prompt="图1为横版画布；图2、图3、图4提供同一角色的身份和服装。",
        additional_negative_prompt="五官变形，身份不一致，无关水印",
    )


@pytest.mark.asyncio
async def test_character_card_queues_and_executes_with_canvas_and_three_identity_references():
    """从真实工具入队到后台执行保留四图职责和标题，不把用户图当成角色或画布。"""
    definition = character_card_definition()
    client = SimpleNamespace(
        upload_input_image=AsyncMock(),
        generate=AsyncMock(return_value=GeneratedWorkflowImage("image/png", b"card")),
    )
    store = SimpleNamespace(get_executable=lambda _: definition)
    service = WorkflowExecutionService(store=store, client=client)
    collector = WorkflowImageCollector()
    collector.submit = AsyncMock(return_value="image-card")
    context = ChatToolContext(
        session_id="shared", user_id="1",
        allowed_tools=frozenset({"local_workflow_generate_image"}),
        workflow_service=service, workflow_collector=collector,
        image_urls=("https://example.invalid/other-person.png",),
    )
    await build_chat_tool_registry().call("local_workflow_generate_image", {
        "workflow_key": "character-card",
        "positive_prompt": "人物设定档案：当前角色的六表情头像、正侧背三视图，横版16:9。",
        "start_reply": "按我的形象画这张角色卡。",
    }, context)
    request = collector.submit.await_args.args[0]
    # 队列序列化后继续保留固定图版本，不依赖父请求内存或用户上传图片。
    request = WorkflowImageRequest.model_validate_json(request.model_dump_json())
    assert request.fixed_reference and request.input_image is None
    await service.generate(
        workflow_key=request.workflow_key, positive_prompt=request.positive_prompt,
        negative_prompt=request.negative_prompt, workflow_sha256=request.workflow_sha256,
    )
    submitted = client.generate.await_args.args[0]
    expected = json.loads(definition.api_json)
    for node_id in ("1", "24", "25", "26"):
        assert submitted[node_id] == expected[node_id]
    encoder = submitted["12"]["inputs"]
    assert [encoder[f"images.image_{i}"] for i in range(1, 5)] == [
        ["1", 0], ["26", 0], ["24", 0], ["25", 0],
    ]
    assert encoder["resolution"] == 1152
    assert submitted["14"]["inputs"]["latent_image"] == ["12", 2]
    assert "三视图" in submitted["2"]["inputs"]["value"]
    assert encoder["negative_prompt"] == definition.additional_negative_prompt
    client.upload_input_image.assert_not_awaited()

    # 排队后替换画布同样改变版本，必须停止，不能带着旧承诺执行新画幅。
    changed = json.loads(definition.api_json)
    changed["1"]["inputs"]["image"] = "chat-reference/" + "e" * 64 + ".png"
    store.get_executable = lambda _: replace(definition, api_json=json.dumps(changed))
    with pytest.raises(WorkflowExecutionError, match="工作流已更新"):
        await service.generate(
            workflow_key=request.workflow_key, positive_prompt=request.positive_prompt,
            negative_prompt=request.negative_prompt, workflow_sha256=request.workflow_sha256,
        )
    client.generate.assert_awaited_once()
