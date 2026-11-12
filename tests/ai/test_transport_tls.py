"""离线验证证书上下文复用不放宽 TLS 校验、环境隔离或连接池所有权。"""

import ssl
from unittest.mock import Mock

import httpx
import pytest

from agent_bot.ai.providers import transport


@pytest.fixture
def isolated_tls_cache():
    """隔离进程级缓存，避免测试顺序掩盖首次证书初始化。"""
    transport._verified_ssl_context.cache_clear()
    yield
    transport._verified_ssl_context.cache_clear()


async def test_default_clients_reuse_verified_context_but_own_separate_pools(
    isolated_tls_cache, monkeypatch,
):
    """一次加载保持默认 CA 与域名验证，关闭一个客户端不能关闭另一个池。"""
    create = Mock(wraps=httpx.create_ssl_context)
    monkeypatch.setattr(httpx, 'create_ssl_context', create)
    monkeypatch.setenv('SSL_CERT_FILE', 'nonexistent-test-ca.pem')
    monkeypatch.setenv('HTTPS_PROXY', 'http://offline.invalid:1')
    clients = [transport.ProviderTransport(), transport.ProviderTransport()]
    try:
        create.assert_called_once_with(trust_env=False)
        context = transport._verified_ssl_context()
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
        assert context.get_ca_certs()
        assert clients[0].http._transport is not clients[1].http._transport
        assert all(not client.http.trust_env and not client.http.follow_redirects
                   for client in clients)
        await clients[0].aclose()
        assert not clients[1].http.is_closed
    finally:
        for client in clients:
            await client.aclose()


async def test_explicit_transport_does_not_initialize_default_tls(isolated_tls_cache, monkeypatch):
    """离线替身与显式 TLS 传输完全保留，不触碰默认 CA 或意外建立真实连接。"""
    create = Mock(side_effect=AssertionError('default TLS must not be initialized'))
    monkeypatch.setattr(httpx, 'create_ssl_context', create)
    client = transport.ProviderTransport(httpx.MockTransport(
        lambda request: httpx.Response(200, json={'models': []}),
    ))
    try:
        assert await client.get_json(
            'https://offline.invalid/models', headers={}, timeout_seconds=1,
        ) == {'models': []}
        create.assert_not_called()
    finally:
        await client.aclose()
