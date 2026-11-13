"""把本地内容类别映射到运行时模型配置。"""

from __future__ import annotations

from dataclasses import dataclass

from agent_bot.agent.catalog import AgentCatalog
from agent_bot.ai.chat_errors import ChatAiRejectedError
from agent_bot.ai.errors import AiError
from agent_bot.content_classifier import ContentCategory
from agent_bot.model_guard import ModelGuardUnavailableError


@dataclass(frozen=True, slots=True)
class ContentModelRouter:
    """保存四类能力的明确模型 ID。"""

    text_model: str
    vision_model: str
    image_model: str
    audio_model: str

    def model_for(self, category: ContentCategory) -> str:
        """返回调用方显式提供的模型，供独立聊天服务使用。"""
        models = {
            ContentCategory.TEXT: self.text_model,
            ContentCategory.IMAGE_UNDERSTANDING: self.vision_model,
            ContentCategory.IMAGE_GENERATION: self.image_model,
            ContentCategory.AUDIO_GENERATION: self.audio_model,
        }
        return models[category]

    async def resolve(self, category: ContentCategory) -> str:
        """固定路由无需数据库读取，与 Agent 路由共用异步调用边界。"""
        return self.model_for(category)


@dataclass(frozen=True, slots=True)
class AgentContentModelRouter:
    """聊天与生图读取当前 Agent 主模型，识图读取其独立视觉模型。"""

    catalog: AgentCatalog
    agent_code: str | None
    audio_model: str

    async def resolve(self, category: ContentCategory) -> str:
        """每次按最新目录解析，修改模型绑定无需重建旧的全局模型配置。"""
        if category == ContentCategory.AUDIO_GENERATION:
            return self.audio_model
        try:
            return await self.catalog.model_reference(
                self.agent_code, vision=category == ContentCategory.IMAGE_UNDERSTANDING,
            )
        except AiError as error:
            # QQ 入口沿用既有配置拒绝与目录不可用分类，不把目录错误当作上游失败。
            if error.status_code >= 500:
                raise ModelGuardUnavailableError(error.code) from error
            raise ChatAiRejectedError(
                error.code, error_code=error.code, status_code=error.status_code,
            ) from error
