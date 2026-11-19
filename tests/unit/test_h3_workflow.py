"""视频时长、配置预算及持久任务契约，不依赖已删除的工作流模板。"""

import pytest

from agent_bot.services.workflow_inputs import WorkflowInputImage
from agent_bot.services.workflows import WorkflowValidationError


def test_h3_allows_explicit_long_budget_without_changing_defaults():
    """本机 H3 耗时超过旧上限，长预算只能由管理员明确配置。"""
    from agent_bot.config import RuntimeConfig

    base = dict(onebot_v11_access_token="x" * 32, chat_session_secret="y" * 32)
    assert RuntimeConfig(**base).chat_local_workflow_timeout_seconds == 500
    configured = RuntimeConfig(**base, chat_local_workflow_timeout_seconds=1800)
    assert configured.chat_local_workflow_timeout_seconds == 1800


def test_admin_explicit_long_timeout_reaches_agent_request():
    """管理入口不再将管理员明确配置的长预算裁到 300 秒。"""
    from types import SimpleNamespace

    from agent_bot.admin.agent_chat import AgentChatProbe, AgentProbeRequest

    probe = AgentChatProbe(SimpleNamespace(config=SimpleNamespace(chat_timeout_seconds=1800)))
    request = probe.request(
        AgentProbeRequest(agent_code="h3", prompt="制作视频", session_id="video"), "req"
    )
    assert request.timeout_seconds == 1800


@pytest.mark.parametrize("duration_seconds", [4, 16, True])
def test_h3_duration_rejects_values_outside_trained_range(duration_seconds):
    """未经验证或非整数秒数不得静默送入 H3 模型。"""

    from agent_bot.services.video_workflows import h3_frame_count

    with pytest.raises(WorkflowValidationError):
        h3_frame_count(duration_seconds)


def test_video_request_persists_selected_duration_without_breaking_legacy_jobs():
    """新任务保存时长，缺少该字段的旧视频任务仍可按原模板恢复。"""

    from agent_bot.services.workflow_execution import WorkflowImageRequest

    image = WorkflowInputImage(
        filename="a" * 64 + ".png",
        subfolder="chat-i2i/" + "b" * 32,
        media_type="image/png",
        size_bytes=100,
        sha256="a" * 64,
    )
    common = {
        "workflow_key": "h3",
        "positive_prompt": "推镜",
        "input_image": image,
        "workflow_sha256": "a" * 64,
        "output_kind": "video",
    }

    legacy = WorkflowImageRequest(**common)
    selected = WorkflowImageRequest(**common, duration_seconds=12)

    assert "duration_seconds" not in legacy.model_dump()
    assert selected.model_dump()["duration_seconds"] == 12
