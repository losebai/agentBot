"""有界模型 HTTP 传输，复用证书上下文但隔离连接池，不自动重试或跟随重定向。"""

import json
import ssl
from collections.abc import Mapping
from contextlib import aclosing
from functools import lru_cache

import httpx
from pydantic import JsonValue

from agent_bot.ai.errors import AiError
from agent_bot.services.request_deadline import remaining_timeout


@lru_cache(maxsize=1)
def _verified_ssl_context() -> ssl.SSLContext:
    """进程内复用默认 CA 校验，忽略环境覆盖；证书包变更须重启进程。"""
    return httpx.create_ssl_context(trust_env=False)


class ProviderTransport:
    """每个调用服务持有独立连接池，仅共享不含请求或凭据的 TLS 校验配置。"""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        """显式传输继续由调用方定义；仅默认网络传输使用共享证书上下文。"""
        self.http = httpx.AsyncClient(
            transport=transport,
            verify=_verified_ssl_context() if transport is None else True,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
            trust_env=False,
        )

    async def iter_bytes(
        self,
        url: str,
        *,
        payload: JsonValue,
        headers: Mapping[str, str],
        timeout_seconds: float,
        method: str = "POST",
        json_body: bool = True,
    ):
        """生成使用 POST，模型发现显式使用 GET；共用限时及安全错误分类。"""
        try:
            async with self.http.stream(
                method,
                url,
                **({"json": payload} if json_body else {}),
                headers=headers,
                timeout=remaining_timeout(timeout_seconds),
            ) as response:
                status = response.status_code
                if not 200 <= status < 300:
                    if status == 429:
                        raise AiError("AI_RATE_LIMITED", status_code=429)
                    if status in {401, 403}:
                        raise AiError("AI_UPSTREAM_AUTH_REJECTED")
                    raise AiError(
                        "AI_UPSTREAM_UNAVAILABLE" if status >= 500 else "AI_UPSTREAM_REJECTED"
                    )
                async for chunk in response.aiter_bytes():
                    remaining_timeout(timeout_seconds)
                    yield chunk
        except httpx.TimeoutException as error:
            raise AiError("AI_TIMEOUT", status_code=504) from error
        except httpx.RequestError as error:
            raise AiError("AI_UPSTREAM_UNAVAILABLE", status_code=503) from error

    async def read_json(
        self,
        url: str,
        *,
        payload: JsonValue,
        headers: Mapping[str, str],
        timeout_seconds: float,
        maximum_bytes: int = 1048576,
        method: str = "POST",
    ) -> JsonValue:
        """按响应字节上限解析 JSON，不能把异常上游内容写入错误信息。"""
        content = bytearray()
        async with aclosing(
            self.iter_bytes(
                url,
                payload=payload,
                headers=headers,
                timeout_seconds=timeout_seconds,
                method=method,
            )
        ) as chunks:
            async for chunk in chunks:
                if len(content) + len(chunk) > maximum_bytes:
                    raise AiError("AI_RESPONSE_TOO_LARGE")
                content.extend(chunk)
        try:
            return json.loads(content)
        except (ValueError, UnicodeError) as error:
            raise AiError("AI_RESPONSE_INVALID") from error

    async def read_bytes(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout_seconds: float,
        maximum_bytes: int,
        method: str = "GET",
        payload: JsonValue = None,
    ) -> bytes:
        """读取供应商返回的二进制媒体，沿用相同的超时、大小和重定向边界。"""
        content = bytearray()
        async with aclosing(
            self.iter_bytes(
                url,
                payload=payload,
                headers=headers,
                timeout_seconds=timeout_seconds,
                method=method,
                json_body=method != "GET",
            )
        ) as chunks:
            async for chunk in chunks:
                if len(content) + len(chunk) > maximum_bytes:
                    raise AiError("AI_RESPONSE_TOO_LARGE")
                content.extend(chunk)
        if not content:
            raise AiError("AI_RESPONSE_INVALID")
        return bytes(content)

    async def get_json(self, url: str, *, headers: Mapping[str, str], timeout_seconds: float):
        """模型列表请求不含正文，只使用服务器读取的供应商地址与凭据。"""
        return await self.read_json(
            url, payload=None, headers=headers, timeout_seconds=timeout_seconds, method="GET"
        )

    async def aclose(self):
        """仅释放本实例连接池，不影响其他服务的在途请求。"""
        await self.http.aclose()
