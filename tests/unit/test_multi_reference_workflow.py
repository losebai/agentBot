"""多图参考保留首图画幅、固定图片权限和后台任务的版本边界。"""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_custom_sampler_workflow import custom_definition
from test_dual_reference_workflow import dual_definition
from test_fixed_reference_workflow import REFERENCE
from test_workflow_inputs import uploaded_image

from agent_bot.services.workflow_execution import (
    GeneratedWorkflowImage,
    WorkflowExecutionError,
    WorkflowExecutionService,
)
from agent_bot.services.workflows import (
    WorkflowDefinition,
    WorkflowValidationError,
    prepare_workflow_prompt,
    validate_workflow_bindings,
)


def multi_definition(*, uploaded: bool = False) -> WorkflowDefinition:
    """完整底图决定画幅，固定底图的头肩与服装裁图分别提供细节。"""
    definition = dual_definition() if uploaded else custom_definition()
    api = json.loads(definition.api_json)
    source_id = "22" if uploaded else "1"
    for node_id, width, height, x, y in (
        ("24", 320, 352, 224, 0), ("25", 448, 512, 160, 288),
    ):
        api[node_id] = {"class_type": "ImageCrop", "inputs": {
            "image": [source_id, 0], "width": width, "height": height, "x": x, "y": y,
        }}
    api["12"]["inputs"].update({
        "images.image_2": ["24", 0], "images.image_3": ["25", 0], "resolution": 0,
    })
    return replace(definition, api_json=json.dumps(api))


@pytest.mark.parametrize("uploaded", [False, True])
def test_multi_reference_preserves_roles_and_only_replaces_user_canvas(uploaded: bool) -> None:
    """并发请求只替换各自上传图，不改裁图来源、坐标、画幅或共享模板。"""
    definition = multi_definition(uploaded=uploaded)
    original = json.loads(definition.api_json)
    images = (uploaded_image(), uploaded_image(subfolder="chat-i2i/" + "c" * 32))
    for seed, image in enumerate(images):
        prompt = prepare_workflow_prompt(
            definition, positive_prompt="全身照，第二图保持身份，第三图参考服装",
            negative_prompt="", seed=seed, input_image=image if uploaded else None,
        )
        expected = json.loads(definition.api_json)
        expected["2"]["inputs"]["value"] = "全身照,第二图保持身份,第三图参考服装"
        expected["14"]["inputs"]["noise_seed"] = seed
        if uploaded:
            expected["1"]["inputs"]["image"] = image.comfy_path
        assert prompt == expected
    assert json.loads(definition.api_json) == original


def test_multi_reference_accepts_separate_controlled_images() -> None:
    """管理员也可直接绑定独立高清人物图和服装图，不强制使用裁图。"""
    definition = multi_definition()
    api = json.loads(definition.api_json)
    for node_id, digest in (("24", "e"), ("25", "f")):
        api[node_id] = {"class_type": "LoadImage", "inputs": {
            "image": REFERENCE.replace("d" * 64, digest * 64),
        }}
    validate_workflow_bindings(replace(definition, api_json=json.dumps(api)))


@pytest.mark.parametrize("change", [
    "missing_slot", "unknown_slot", "too_many", "null_slot", "duplicate", "mask_output",
    "uncontrolled_path", "hidden_loader", "upload_crop", "nested_crop", "crop_mask",
    "dynamic_crop", "negative_crop", "empty_crop", "bool_crop", "other_transform",
])
def test_multi_reference_rejects_ambiguous_or_uncontrolled_images(change: str) -> None:
    """多图不能暗读其他文件、跳号、重复引用或把用户上传伪装成固定身份图。"""
    definition = multi_definition(uploaded=change == "upload_crop")
    api = json.loads(definition.api_json)
    encoder = api["12"]["inputs"]
    if change == "missing_slot":
        encoder.pop("images.image_2")
    elif change == "unknown_slot":
        encoder["images.image_03"] = encoder.pop("images.image_3")
    elif change == "too_many":
        for index in range(4, 18):
            api[str(index + 30)] = {"class_type": "LoadImage", "inputs": {"image": REFERENCE}}
            encoder[f"images.image_{index}"] = [str(index + 30), 0]
    elif change == "null_slot":
        encoder["images.image_3"] = None
    elif change == "duplicate":
        encoder["images.image_3"] = ["24", 0]
    elif change == "mask_output":
        encoder["images.image_3"] = ["25", 1]
    elif change == "uncontrolled_path":
        api["1"]["inputs"]["image"] = "../private.png"
    elif change == "hidden_loader":
        api["26"] = {"class_type": "LoadImage", "inputs": {"image": REFERENCE}}
    elif change == "upload_crop":
        # 即使模板占位路径来自受控目录，执行时仍会被用户上传替换。
        api["1"]["inputs"]["image"] = REFERENCE
        api["24"]["inputs"]["image"] = ["1", 0]
    elif change == "nested_crop":
        api["25"]["inputs"]["image"] = ["24", 0]
    elif change == "crop_mask":
        api["24"]["inputs"]["image"] = ["1", 1]
    elif change == "dynamic_crop":
        api["24"]["inputs"]["width"] = ["2", 0]
    elif change == "negative_crop":
        api["24"]["inputs"]["x"] = -1
    elif change == "empty_crop":
        api["24"]["inputs"]["width"] = 0
    elif change == "bool_crop":
        api["24"]["inputs"]["width"] = True
    elif change == "other_transform":
        api["24"]["class_type"] = "ImageScaleBy"
    with pytest.raises(WorkflowValidationError):
        validate_workflow_bindings(replace(definition, api_json=json.dumps(api)))


@pytest.mark.asyncio
async def test_fixed_multi_reference_executes_without_user_upload_and_pins_crops() -> None:
    """新固定模式复用后台协议，修改裁图后已排队任务必须失败。"""
    definition = multi_definition()
    client = SimpleNamespace(
        upload_input_image=AsyncMock(),
        generate=AsyncMock(return_value=GeneratedWorkflowImage(media_type="image/png", data=b"ok")),
    )
    store = SimpleNamespace(get_executable=lambda _: definition)
    service = WorkflowExecutionService(store=store, client=client)
    request = await service.prepare_request(
        workflow_key=definition.workflow_key, positive_prompt="站立全身照", negative_prompt="",
        image_urls=("https://example.com/ignored.png",), request_scope="a" * 32,
    )
    assert request.fixed_reference and request.input_image is None
    result = await service.generate(
        workflow_key=request.workflow_key, positive_prompt=request.positive_prompt,
        negative_prompt=request.negative_prompt, workflow_sha256=request.workflow_sha256,
    )
    assert result.data == b"ok"
    client.upload_input_image.assert_not_called()
    assert client.generate.call_args.args[0]["24"]["inputs"]["image"] == ["1", 0]

    api = json.loads(definition.api_json)
    api["24"]["inputs"]["x"] += 32
    store.get_executable = lambda _: replace(definition, api_json=json.dumps(api))
    with pytest.raises(WorkflowExecutionError, match="已更新"):
        await service.generate(
            workflow_key=request.workflow_key, positive_prompt=request.positive_prompt,
            negative_prompt=request.negative_prompt, workflow_sha256=request.workflow_sha256,
        )
    assert client.generate.call_count == 1
