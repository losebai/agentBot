"""校验 DSH 集成专用令牌，绝不复用管理员密码。"""

from __future__ import annotations

import secrets

from fastapi import HTTPException


def require_dsh_token(authorization: str | None, expected: str) -> None:
    """DSH 集成未配置令牌时拒绝调用，避免免登录管理模式扩大权限。"""
    scheme, separator, supplied = (authorization or "").partition(" ")
    if (
        not expected
        or scheme.casefold() != "bearer"
        or not separator
        or not secrets.compare_digest(supplied.encode(), expected.encode())
    ):
        raise HTTPException(401, "DSH 集成认证失败", headers={"WWW-Authenticate": "Bearer"})
