"""提供管理员查看 DSH 提案的独立页面，不提供额外认证入口。"""

from collections.abc import Callable

from fastapi import FastAPI
from starlette.responses import Response

from agent_bot.dsh.config import DshEmbedConfig


def install_review_routes(app: FastAPI, *, render_index: Callable[[], Response]) -> None:
    """复用已打包的页面资源，所有读写仍由管理 API 独立认证。"""
    try:
        embed = DshEmbedConfig.from_environment()
    except ValueError:
        # 嵌入来源配置错误时，仍允许管理员直接打开页面。
        embed = None

    @app.get("/dsh/review", include_in_schema=False)
    async def review_index() -> Response:
        """默认禁止嵌入，仅允许已显式登记的本机 DSH 来源。"""
        response = render_index()
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        ancestors = embed.origin if embed else "'none'"
        response.headers["Content-Security-Policy"] = f"frame-ancestors {ancestors}"
        return response
