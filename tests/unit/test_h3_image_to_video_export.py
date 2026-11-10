"""具名 H3 图生视频画布与 API 的导入、绑定和受控输出回归。"""

import copy
import json
from pathlib import Path

import pytest

from agent_bot.services.workflow_inputs import WorkflowInputImage
from agent_bot.services.workflows import (
    WorkflowCatalogImporter,
    WorkflowValidationError,
    prepare_workflow_prompt,
    validate_workflow_bindings,
)

RESOURCE = Path("src/resources/minimax_h3_image_to_video_api.json")
CANVAS = Path("workflows/minimax-h3/minimax_h3_image_to_video.json")


def test_named_h3_canvas_and_api_prepare_the_same_authorized_video():
    """两种导入入口执行同一链路，只绑定当前请求图片、运动描述和种子。"""
    importer = WorkflowCatalogImporter()
    api_definition = importer.parse_json(RESOURCE.name, RESOURCE.read_text("utf-8"))
    canvas_definition = importer.parse_json(CANVAS.name, CANVAS.read_text("utf-8"))
    image = WorkflowInputImage(
        filename="a" * 64 + ".png",
        subfolder="chat-i2i/" + "b" * 32,
        media_type="image/png",
        size_bytes=100,
        sha256="a" * 64,
    )
    prepared = []
    for definition in (api_definition, canvas_definition):
        assert definition.workflow_type == "image_to_video"
        assert definition.executable and not definition.enabled
        validate_workflow_bindings(definition)
        prepared.append(prepare_workflow_prompt(
            definition,
            positive_prompt="人物抬手挥动，镜头固定，轻微环境声",
            negative_prompt="",
            seed=42,
            input_image=image,
        ))
    # UI 转换不保留节点标题，因此比较节点类型及实际执行参数。
    assert {
        key: {"class_type": node["class_type"], "inputs": node["inputs"]}
        for key, node in prepared[0].items()
    } == prepared[1]
    prompt = prepared[0]
    assert prompt["1"]["inputs"]["image"] == image.comfy_path
    assert prompt["6"]["inputs"]["prompt"] == "人物抬手挥动,镜头固定,轻微环境声"
    assert prompt["8"]["inputs"]["noise_seed"] == 42
    assert prompt["17"]["inputs"]["image"] == ["1", 0]
    assert prompt["14"]["inputs"]["images"] == ["21", 0]
    assert prompt["13"]["inputs"]["samples"] == ["11", 0]
    assert prompt["14"]["inputs"]["audio"] == ["13", 0]
    assert prompt["15"]["inputs"]["format.codec"] == "h264"
    assert prompt["15"]["inputs"]["filename_prefix"] == "video/agent_bot_h3_image_to_video"


@pytest.mark.parametrize("mutation", ["static_frames", "foreign_guide", "second_output"])
def test_named_h3_export_rejects_broken_video_or_foreign_image(mutation):
    """具名导出仍通过既有授权和唯一视频输出约束，不绕过实际采样链。"""
    api = json.loads(RESOURCE.read_text("utf-8"))
    if mutation == "static_frames":
        api["14"]["inputs"]["images"] = ["1", 0]
    elif mutation == "foreign_guide":
        api["17"]["inputs"]["image"] = ["12", 0]
    else:
        api["99"] = copy.deepcopy(api["15"])
    with pytest.raises(WorkflowValidationError):
        WorkflowCatalogImporter().parse_json(RESOURCE.name, json.dumps(api))
