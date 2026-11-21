"""使用发布资源路径提供管理页面，不覆盖机器人 API 路由。"""

from importlib.metadata import distribution
from pathlib import Path

from fastapi import FastAPI
from starlette.responses import FileResponse, JSONResponse
from starlette.staticfiles import StaticFiles


def install_static(
    app: FastAPI, directory: Path | None = None, *, dsh_embed_password_required: bool = False,
    dsh_review_enabled: bool = False,
) -> None:
    """安装常规静态资源；DSH 审查入口只在已装配管理接口时开放。"""
    root = directory or Path(distribution('taobot').locate_file('agent_bot/static'))
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="management-assets")

    def render_index() -> FileResponse | JSONResponse:
        """统一生成管理页响应，嵌入入口复用同一构建产物。"""
        if not (root / "index.html").is_file():
            return JSONResponse(
                {"code": "UI_NOT_BUILT", "message": "请先在 web 目录构建管理界面"}, status_code=503
            )
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    async def index():
        """普通入口不改变，避免 DSH 集成影响原有管理页面。"""
        return render_index()

    if dsh_embed_password_required:
        from agent_bot.dsh.embed import install_embed

        install_embed(app, render_index=render_index)
    if dsh_review_enabled:
        from agent_bot.dsh.review_routes import install_review_routes

        install_review_routes(app, render_index=render_index)
