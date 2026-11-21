"""验证 DSH HTTP 适配器的凭据隔离、响应边界和错误脱敏。"""

import httpx
import pytest

from agent_bot.dsh.bridge import new_context
from agent_bot.dsh.client import DshClientConfig, DshHttpBridge
from agent_bot.dsh.contracts import DshCallRequest

TOKEN = "dsh-service-token-that-is-at-least-32-characters"
REQUEST_ID = "request_123456789"


def make_request() -> DshCallRequest:
    """生成与模拟桥接响应关联的探针。"""
    return DshCallRequest(context=new_context(REQUEST_ID, "agentbot"), operation="status")


async def test_client_sends_bridge_token_and_parses_result():
    """只发送专用 Bearer 令牌，并验证对端回显的请求编号。"""
    async def handler(request: httpx.Request) -> httpx.Response:
        """模拟 DSH 侧探针，不访问网络。"""
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        return httpx.Response(200, json={
            "request_id": REQUEST_ID, "status": "completed", "result": {"ok": True},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await DshHttpBridge(
            DshClientConfig("http://127.0.0.1:1/call", TOKEN), client,
        ).call(make_request())
    assert result.status == "completed" and result.result == {"ok": True}


@pytest.mark.parametrize(("status", "body", "code"), [
    (500, b"secret path and command", "DSH_BRIDGE_REJECTED"),
    (302, b"secret redirect", "DSH_BRIDGE_REJECTED"),
    (200, b"x" * 1025, "DSH_RESPONSE_TOO_LARGE"),
    (200, b'{"request_id":"other","status":"completed"}', "DSH_RESPONSE_INVALID"),
])
async def test_client_rejects_unsafe_or_unrelated_responses(status, body, code):
    """上游拒绝、跳转、越界正文和错配回执均不能当作成功。"""
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        """记录是否发生了未经允许的跳转或重放。"""
        calls.append(request.url.path)
        return httpx.Response(status, content=body, headers={"Location": "/unexpected"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await DshHttpBridge(
            DshClientConfig("http://127.0.0.1:1/call", TOKEN, max_response_bytes=1024), client,
        ).call(make_request())
    assert calls == ["/call"]
    assert result.error is not None and result.error.code == code
    assert "secret" not in result.error.message
