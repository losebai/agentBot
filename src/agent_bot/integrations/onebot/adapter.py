"""OneBot 的入站路由、出站目标与凭据均绑定 QQ，保留上游事件及 API 协议。"""

import asyncio
import hmac
import json
from collections.abc import Callable
from hmac import compare_digest
from typing import Any

from nonebot.adapters.onebot.utils import get_auth_bearer
from nonebot.adapters.onebot.v11 import Adapter, Bot
from nonebot.adapters.onebot.v11.event import LifecycleMetaEvent
from nonebot.adapters.onebot.v11.exception import ApiNotAvailable, NetworkError
from nonebot.adapters.onebot.v11.utils import handle_api_result, log
from nonebot.drivers import (
    URL,
    ASGIMixin,
    Driver,
    HTTPClientMixin,
    HTTPServerSetup,
    Request,
    Response,
    WebSocket,
    WebSocketServerSetup,
)
from nonebot.exception import WebSocketClosed
from nonebot.utils import DataclassEncoder
from pydantic import SecretStr

from agent_bot.onebot_config import (
    OneBotAccountConnection,
    account_http_path,
    account_ws_path,
)


class AccountTokenAdapter(Adapter):
    """按 QQ 绑定协议、地址和凭据，不通过修改上游全局状态切换账号。"""

    def __init__(
        self, driver: Driver, *, account_tokens: dict[str, SecretStr] | None = None,
        accounts: dict[str, OneBotAccountConnection] | None = None,
        token_resolver: Callable[[str], SecretStr | None] | None = None,
    ) -> None:
        """活动连接来自启动快照；保存账号配置后只有重启才替换路由和连接。"""
        self._accounts = accounts or {}
        self._account_tokens = account_tokens or {}
        self._token_resolver = token_resolver
        self._legacy_self_id: str | None = None
        super().__init__(driver)

    def _setup(self) -> None:
        """账号配置存在时只注册专用路由，公共路由不能绕过地址归属校验。"""
        if not self._accounts:
            super()._setup()
            return
        if isinstance(self.driver, ASGIMixin):
            for account_id, connection in self._accounts.items():
                if connection.mode == "reverse_ws":
                    self.setup_websocket_server(WebSocketServerSetup(
                        URL(account_ws_path(account_id)), f"QQ {account_id} WS", self._handle_ws,
                    ))
                elif connection.mode == "http":
                    self.setup_http_server(HTTPServerSetup(
                        URL(account_http_path(account_id)), "POST", f"QQ {account_id} HTTP",
                        self._handle_http,
                    ))
        if any(item.mode == "forward_ws" for item in self._accounts.values()):
            self.on_ready(self._start_forward)
        self.driver.on_shutdown(self._stop)

    def _check_account_route(self, request: Request, mode: str) -> Response | None:
        """URL、协议与认证头必须共同属于同一账号，改 X-Self-ID 不能跨账号接入。"""
        if not self._accounts:
            return None
        account_id = request.headers.get("x-self-id", "")
        connection = self._accounts.get(account_id)
        expected_path = (account_ws_path(account_id) if mode == "reverse_ws"
                         else account_http_path(account_id))
        if (connection is None or connection.mode != mode
                or request.url.path != expected_path):
            return Response(403, content="QQ account does not match connection address")
        return None

    def _check_access_token(self, request: Request) -> Response | None:
        """账号映射启用后，未知账号及其他账号的密钥都不能走全局 Token 回退。"""
        account_id = request.headers.get("x-self-id", "")
        if self._accounts:
            connection = self._accounts.get(account_id)
            expected = connection.access_token if connection else None
        elif self._token_resolver is not None:
            expected = self._token_resolver(account_id)
        elif self._account_tokens:
            expected = self._account_tokens.get(account_id)
        else:
            # 未迁移的外部部署只允许一个 QQ 使用旧凭据，多 QQ 必须显式配置映射。
            if self._legacy_self_id is not None and self._legacy_self_id != account_id:
                return Response(403, content="Configure a separate token for this QQ account")
            response = super()._check_access_token(request)
            if response is None:
                self._legacy_self_id = account_id
            return response
        supplied = get_auth_bearer(request.headers.get("authorization"))
        if expected is None or supplied is None or not compare_digest(
            expected.get_secret_value().encode("utf-8"), supplied.encode("utf-8"),
        ):
            return Response(403, content="QQ account or WebSocket token is invalid")
        return None

    async def _handle_ws(self, websocket: WebSocket) -> None:
        """握手 QQ 身份同时约束后续事件，避免通过消息正文冒用另一个租户的 QQ。"""
        if response := self._check_account_route(websocket.request, "reverse_ws"):
            await websocket.close(1008, str(response.content))
            return
        await super()._handle_ws(AccountWebSocket(websocket))

    async def _handle_http(self, request: Request) -> Response:
        """启用账号凭据后，HTTP 上报也必须携带本账号 Token，不能绕过 WS 鉴权。"""
        if response := self._check_account_route(request, "http"):
            return response
        if self._accounts or self._token_resolver is not None or self._account_tokens:
            response = self._check_access_token(request)
            if response is not None:
                return response
            if request.content:
                data = json.loads(request.content)
                if (isinstance(data, dict) and "post_type" in data
                        and str(data.get("self_id")) != request.headers.get("x-self-id")):
                    return Response(403, content="QQ event identity does not match connection")
        return await super()._handle_http(request)

    def _check_signature(self, request: Request) -> Response | None:
        """HTTP 签名使用本 QQ 的秘密，账号配置启用后不再引用全局签名密钥。"""
        if not self._accounts:
            return super()._check_signature(request)
        connection = self._accounts.get(request.headers.get("x-self-id", ""))
        if connection is None:
            return Response(403, content="Unknown QQ account")
        if connection.http_secret is None:
            return None
        content = request.content
        if content is None:
            return Response(400, content="Missing Content")
        body = content.encode("utf-8") if isinstance(content, str) else content
        signature = "sha1=" + hmac.new(
            connection.http_secret.get_secret_value().encode("utf-8"), body, "sha1",
        ).hexdigest()
        if not compare_digest(signature.encode(), request.headers.get("x-signature", "").encode()):
            return Response(403, content="Signature is invalid")
        return None

    async def _start_forward(self) -> None:
        """每条正向连接同时携带预期 QQ、目标地址和本账号凭据。"""
        if not self._accounts:
            await super()._start_forward()
            return
        for account_id, connection in self._accounts.items():
            if connection.mode == "forward_ws":
                task = asyncio.create_task(self._forward_account_ws(account_id, connection))
                task.add_done_callback(self.tasks.discard)
                self.tasks.add(task)

    async def _forward_account_ws(
        self, account_id: str, connection: OneBotAccountConnection,
    ) -> None:
        """正向 WS 首个生命周期与后续事件均校验 QQ；退出时释放当前连接与 Bot。"""
        request = Request("GET", connection.websocket_url, timeout=30, headers={
            "Authorization": "Bearer " + connection.access_token.get_secret_value(),
            "X-Self-ID": account_id,
        })
        while True:
            bot: Bot | None = None
            try:
                async with self.websocket(request) as socket:
                    while True:
                        data = json.loads(await socket.receive())
                        if (isinstance(data, dict) and "post_type" in data
                                and str(data.get("self_id")) != account_id):
                            await socket.close(1008, "QQ event identity does not match connection")
                            log("ERROR", f"QQ {account_id} 正向连接的账号不匹配，请检查账号地址。")
                            return
                        event = self.json_to_event(data)
                        if event is None:
                            continue
                        if bot is None:
                            if (not isinstance(event, LifecycleMetaEvent)
                                    or event.sub_type != "connect"):
                                continue
                            if account_id in self.bots:
                                await socket.close(1008, "Duplicate QQ account")
                                return
                            bot = Bot(self, account_id)
                            self.bot_connect(bot)
                            self.connections[account_id] = socket
                        task = asyncio.create_task(bot.handle_event(event))
                        task.add_done_callback(self.tasks.discard)
                        self.tasks.add(task)
            except asyncio.CancelledError:
                raise
            except Exception:
                # 第三方异常可能含 URL 或认证头，只记录所属 QQ；沿用上游断线重连间隔。
                log("WARNING", f"QQ {account_id} 正向 WebSocket 已断开，3 秒后重连。")
            finally:
                if bot is not None:
                    self.connections.pop(account_id, None)
                    self.bot_disconnect(bot)
            await asyncio.sleep(3)

    async def _call_api(self, bot: Bot, api: str, **data: Any) -> Any:
        """WS 使用本账号连接；HTTP 仅允许明确绑定的 API 根地址与凭据。"""
        if not self._accounts or bot.self_id in self.connections:
            return await super()._call_api(bot, api, **data)
        connection = self._accounts.get(bot.self_id)
        if (connection is None or connection.mode != "http"
                or not isinstance(self.driver, HTTPClientMixin)):
            raise ApiNotAvailable
        request = Request(
            "POST", connection.api_root.rstrip("/") + "/" + api,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + connection.access_token.get_secret_value()},
            timeout=data.get("_timeout", self.config.api_timeout),
            content=json.dumps(data, cls=DataclassEncoder),
        )
        try:
            response = await self.driver.request(request)
        except Exception:
            raise NetworkError("QQ account HTTP API request failed") from None
        if not 200 <= response.status_code < 300 or not response.content:
            raise NetworkError("QQ account HTTP API returned an invalid response")
        return handle_api_result(json.loads(response.content))


class AccountWebSocket(WebSocket):
    """把事件身份绑定握手账号，其他收发和资源释放继续交给驱动。"""

    def __init__(self, socket: WebSocket) -> None:
        """只保存当前连接引用，不缓存事件或密钥。"""
        super().__init__(request=socket.request)
        self.socket = socket

    @property
    def closed(self) -> bool:
        """关闭状态由实际驱动维护。"""
        return self.socket.closed

    async def accept(self) -> None:
        """上游完成鉴权后才允许驱动接受连接。"""
        await self.socket.accept()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        """保持上游退出时关闭连接的资源所有权。"""
        await self.socket.close(code, reason)

    async def receive(self) -> str | bytes:
        """API 回执没有 self_id；上报事件则必须匹配握手时已认证的 QQ。"""
        raw = await self.socket.receive()
        data = json.loads(raw)
        if (isinstance(data, dict) and "post_type" in data
                and str(data.get("self_id")) != self.request.headers.get("x-self-id")):
            await self.close(1008, "QQ event identity does not match connection")
            raise WebSocketClosed(1008)
        return raw

    async def receive_text(self) -> str:
        """文本读取复用同一个身份校验入口。"""
        value = await self.receive()
        return value.decode("utf-8") if isinstance(value, bytes) else value

    async def receive_bytes(self) -> bytes:
        """二进制读取同样不能绕过事件身份校验。"""
        value = await self.receive()
        return value.encode("utf-8") if isinstance(value, str) else value

    async def send_text(self, data: str) -> None:
        """发送继续使用当前账号已经建立的连接。"""
        await self.socket.send_text(data)

    async def send_bytes(self, data: bytes) -> None:
        """二进制发送不改变协议内容。"""
        await self.socket.send_bytes(data)
