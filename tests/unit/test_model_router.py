import pytest

from agent.conftest import agent_database as agent_database
from agent.conftest import agent_params as agent_params
from agent.conftest import seeded_model as seeded_model
from agent_bot.agent.catalog import AgentCatalog
from agent_bot.agent.contracts import AgentCreate, AgentUpdate
from agent_bot.ai.chat_errors import ChatAiRejectedError
from agent_bot.ai.contracts import ModelCreate, ModelMediaCapabilities
from agent_bot.content_classifier import ContentCategory
from agent_bot.model_router import AgentContentModelRouter, ContentModelRouter
from media.conftest import media_database as media_database


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        (ContentCategory.TEXT, "chat-model"),
        (ContentCategory.IMAGE_UNDERSTANDING, "vision-model"),
        (ContentCategory.IMAGE_GENERATION, "image-model"),
        (ContentCategory.AUDIO_GENERATION, "audio-model"),
    ],
)
def test_router_returns_independent_model_for_each_category(
    category: ContentCategory,
    expected: str,
) -> None:
    """独立服务显式指定各类模型时，固定路由保留原有选择语义。"""
    router = ContentModelRouter(
        text_model="chat-model",
        vision_model="vision-model",
        image_model="image-model",
        audio_model="audio-model",
    )

    assert router.model_for(category) == expected


async def test_agent_router_reads_current_bindings_and_never_uses_retired_defaults(
    seeded_model, agent_params, media_database,
):
    """主模型、视觉与音频来源明确；目录更新后的下一次解析立即读取新绑定。"""
    models, provider, main = seeded_model
    vision = await models.create_model(ModelCreate(
        upstream_model="vision", provider_id=provider.id, enabled=True,
        media=ModelMediaCapabilities(vision_enabled=True),
    ))
    catalog = AgentCatalog(agent_params, connect=media_database.connect)
    agent = await catalog.create_agent(AgentCreate(
        name="助手", code="helper", enabled=True, model_id=main.id, vision_model_id=vision.id,
    ))
    router = AgentContentModelRouter(catalog, "helper", "audio")
    assert await router.resolve(ContentCategory.TEXT) == main.reference
    assert await router.resolve(ContentCategory.IMAGE_GENERATION) == main.reference
    assert await router.resolve(ContentCategory.IMAGE_UNDERSTANDING) == vision.reference
    assert await router.resolve(ContentCategory.AUDIO_GENERATION) == "audio"
    await catalog.update_agent(agent.id, AgentUpdate(expected_revision=1, model_id=vision.id))
    assert await router.resolve(ContentCategory.TEXT) == vision.reference


@pytest.mark.parametrize("code", [None, "missing", "disabled", "no-vision"])
async def test_agent_router_reports_missing_bindings_explicitly(
    seeded_model, agent_params, agent_database, code,
):
    """没有角色、禁用角色和缺少视觉绑定均明确报错，不切换到其他目录项。"""
    _, _, main = seeded_model
    catalog = AgentCatalog(agent_params, connect=agent_database.connect)
    await catalog.create_agent(AgentCreate(
        name="禁用", code="disabled", model_id=main.id,
    ))
    await catalog.create_agent(AgentCreate(
        name="没有识图", code="no-vision", model_id=main.id, enabled=True,
    ))
    router = AgentContentModelRouter(catalog, code, "audio")
    with pytest.raises(ChatAiRejectedError) as rejected:
        await router.resolve(ContentCategory.IMAGE_UNDERSTANDING)
    assert rejected.value.error_code == {
        None: "AGENT_REQUIRED", "missing": "AGENT_CONFIG_NOT_FOUND",
        "disabled": "AGENT_CONFIG_DISABLED", "no-vision": "AGENT_VISION_MODEL_REQUIRED",
    }[code]
