"""为 DSH 提供独立的管理页入口，不签发或转发管理凭据。"""

import logging
from collections.abc import Callable

from fastapi import FastAPI
from starlette.responses import Response

from agent_bot.dsh.config import DshEmbedConfig

logger = logging.getLogger(__name__)


def install_embed(app: FastAPI, *, render_index: Callable[[], Response]) -> None:
    """由具备管理密码的宿主调用；配置错误不阻断原有业务。"""
    try:
        config = DshEmbedConfig.from_environment()
    except ValueError:
        logger.warning("DSH 嵌入未启用：请配置有效的本机 DSH 来源")
        return
    if config is None:
        return

    @app.get("/dsh/management", include_in_schema=False)
    async def embedded_management() -> Response:
        """导航不一定发送 Origin，由浏览器用 frame-ancestors 校验所有祖先页面。"""
        response = render_index()
        response.headers["Content-Security-Policy"] = f"frame-ancestors {config.origin}"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
