"""管理密码校验与固定七天的浏览器会话。"""

import hmac
import secrets
from collections.abc import Awaitable, Callable
from time import time
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Request, Response

SESSION_SECONDS = 7 * 24 * 60 * 60
SESSION_PATH = "/api/v1"


def require_token(authorization: str | None, expected: str) -> None:
    """空密码直接允许管理访问；设置密码后拒绝缺失或错误的认证头。"""
    if not expected:
        return
    scheme, separator, supplied = (authorization or "").partition(" ")
    if (
        scheme.casefold() != "bearer"
        or not separator
        or not secrets.compare_digest(supplied.encode(), expected.encode())
    ):
        raise HTTPException(401, "管理密码无效", headers={"WWW-Authenticate": "Bearer"})


def install_admin_auth(
    app: FastAPI, password: str, session_secret: str,
) -> Callable[..., Awaitable[None]]:
    """装配工作台会话接口，保留显式 Bearer 认证和空密码模式。"""
    key = hmac.digest(
        session_secret.encode(), b"agent_bot:admin-session:v1:" + password.encode(), "sha256",
    )

    def cookie_name(request: Request) -> str:
        """浏览器 Cookie 不按端口隔离，为同一主机上的多个工作台使用不同名称。"""
        port = request.url.port or (443 if request.url.scheme == "https" else 80)
        return f"taobot_admin_session_{port}"

    def signature(request: Request, expires: str) -> str:
        """签名绑定来源，其他端口或站点不能接受这张会话。"""
        payload = f"{request.url.scheme}://{request.url.netloc}:{expires}"
        return hmac.digest(key, payload.encode(), "sha256").hex()

    def remaining(request: Request) -> int | None:
        """仅报告通过签名校验且未到期的 Cookie，不向页面暴露会话值。"""
        cookie = request.cookies.get(cookie_name(request))
        if not password or cookie is None:
            return None
        expires, separator, supplied = cookie.partition(".")
        if not separator or len(expires) > 12 or not expires.isascii() or not expires.isdecimal():
            return None
        if not hmac.compare_digest(supplied.encode(), signature(request, expires).encode()):
            return None
        seconds = int(expires) - int(time())
        return seconds if seconds > 0 else None

    def require_same_origin(request: Request) -> None:
        """浏览器自动附带 Cookie，写请求不能仅靠 Cookie 证明操作来自工作台。"""
        origin = request.headers.get("origin")
        withheld_origin = (
            origin == "null" and request.headers.get("sec-fetch-site") == "same-origin"
        )
        if origin != f"{request.url.scheme}://{request.url.netloc}" and not withheld_origin:
            raise HTTPException(403, "管理会话操作仅允许同源请求")

    async def authorize(
        request: Request, authorization: Annotated[str | None, Header()] = None,
    ) -> None:
        """显式认证头单独校验；浏览器没有认证头时验证当前会话。"""
        if not password or authorization is not None or remaining(request) is None:
            require_token(authorization, password)
        elif request.method not in {"GET", "HEAD", "OPTIONS"}:
            require_same_origin(request)

    @app.get("/api/v1/auth")
    async def auth_mode(request: Request) -> dict[str, bool | int]:
        """公开登录模式，只有有效会话才报告剩余时长。"""
        result: dict[str, bool | int] = {"password_required": bool(password)}
        seconds = remaining(request)
        if seconds is not None:
            result["session_expires_in"] = seconds
        return result

    @app.post("/api/v1/auth", status_code=204, response_class=Response)
    async def login(
        request: Request, authorization: Annotated[str | None, Header()] = None,
    ) -> Response:
        """只用管理员密码建立新会话；旧会话不能续期。"""
        require_same_origin(request)
        require_token(authorization, password)
        response = Response(status_code=204)
        if password:
            expires = str(int(time()) + SESSION_SECONDS)
            response.set_cookie(
                cookie_name(request), f"{expires}.{signature(request, expires)}",
                max_age=SESSION_SECONDS, path=SESSION_PATH, httponly=True,
                secure=request.url.scheme == "https", samesite="strict",
            )
        return response

    @app.delete("/api/v1/auth", status_code=204, response_class=Response)
    async def logout(request: Request) -> Response:
        """清除当前浏览器会话，过期会话也可以退出。"""
        require_same_origin(request)
        response = Response(status_code=204)
        response.delete_cookie(
            cookie_name(request), path=SESSION_PATH, httponly=True,
            secure=request.url.scheme == "https", samesite="strict",
        )
        return response

    return authorize
