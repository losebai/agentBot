"""调用外部 DSH Bridge 的有界 HTTP 适配器，不把 DSH GUI 当成 API。"""

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from agent_bot.dsh.contracts import DshCallRequest, DshCallResponse, DshError


@dataclass(frozen=True, slots=True)
class DshClientConfig:
    """目标由部署方设置，只允许本机固定地址，不携带管理员凭据。"""

    endpoint: str
    token: str = field(repr=False)
    timeout_seconds: float = 30
    max_response_bytes: int = 256_000

    def __post_init__(self) -> None:
        """拒绝含凭据的 URL、外部地址和有歧义的 Bearer 值。"""
        parsed = urlsplit(self.endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname not in {"127.0.0.1", "::1"}
            or not parsed.port
            or parsed.username is not None
            or parsed.query or parsed.fragment
        ):
            raise ValueError("DSH Bridge endpoint must be an explicit loopback HTTP(S) URL")
        if not 1 <= self.timeout_seconds <= 120 or not 1024 <= self.max_response_bytes <= 256_000:
            raise ValueError("DSH Bridge limits are outside the supported range")
        if not re.fullmatch(r"[!-~]{32,256}", self.token):
            raise ValueError("DSH Bridge token must contain 32-256 visible ASCII characters")


def _failure(request_id: str, code: str, message: str) -> DshCallResponse:
    """错误详情不使用对端提供的文本。"""
    return DshCallResponse(
        request_id=request_id, status="failed", error=DshError(code=code, message=message),
    )


class DshHttpBridge:
    """使用固定凭据访问本机桥接，禁止代理、跳转及自动重放。"""

    def __init__(self, config: DshClientConfig, client: httpx.AsyncClient | None = None) -> None:
        """生产连接不继承代理环境变量；测试可以注入离线客户端。"""
        self.config = config
        self._client = client or httpx.AsyncClient(trust_env=False)
        self._owns_client = client is None

    async def call(self, request: DshCallRequest) -> DshCallResponse:
        """发送有总期限的请求；流式计数后才解析，回复必须关联本次调用。"""
        request_id = request.context.request_id
        remaining = (request.context.deadline - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            return _failure(request_id, "DSH_CALL_DEADLINE", "DSH 请求已超过截止时间")
        try:
            async with asyncio.timeout(min(remaining, self.config.timeout_seconds)):
                async with self._client.stream(
                    "POST", self.config.endpoint, follow_redirects=False,
                    headers={"Authorization": f"Bearer {self.config.token}",
                             "Accept-Encoding": "identity"},
                    json=request.model_dump(mode="json"),
                ) as response:
                    if not response.is_success:
                        return _failure(request_id, "DSH_BRIDGE_REJECTED", "DSH Bridge 拒绝了请求")
                    if response.headers.get("content-encoding", "identity") != "identity":
                        return _failure(request_id, "DSH_RESPONSE_INVALID", "DSH 返回格式无效")
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        if len(body) + len(chunk) > self.config.max_response_bytes:
                            return _failure(request_id, "DSH_RESPONSE_TOO_LARGE", "DSH 响应过大")
                        body.extend(chunk)
            result = DshCallResponse.model_validate_json(bytes(body))
            if result.request_id != request_id:
                return _failure(request_id, "DSH_RESPONSE_INVALID", "DSH 返回的请求标识不匹配")
            if result.status == "failed":
                return _failure(request_id, "DSH_REMOTE_FAILED", "DSH 未能完成请求")
            return result
        except ValidationError:
            return _failure(request_id, "DSH_RESPONSE_INVALID", "DSH 返回格式无效")
        except (httpx.TimeoutException, TimeoutError):
            return _failure(request_id, "DSH_CALL_DEADLINE", "DSH 调用超时")
        except httpx.HTTPError:
            return _failure(request_id, "DSH_BRIDGE_UNAVAILABLE", "DSH Bridge 暂时不可用")

    async def aclose(self) -> None:
        """只关闭适配器拥有的客户端。"""
        if self._owns_client:
            await self._client.aclose()
