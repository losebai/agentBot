"""验证 DSH 集成配置与既有业务配置隔离。"""

import pytest

from agent_bot.dsh.config import DshEmbedConfig


def test_dsh_embed_is_disabled_by_default(monkeypatch):
    """没有显式变量时不加载 DSH 入口。"""
    monkeypatch.delenv("AGENT_BOT_DSH_EMBED_ENABLED", raising=False)
    assert DshEmbedConfig.from_environment() is None


def test_dsh_embed_accepts_only_loopback_origin(monkeypatch):
    monkeypatch.setenv("AGENT_BOT_DSH_EMBED_ENABLED", "1")
    monkeypatch.setenv("AGENT_BOT_DSH_EMBED_ORIGIN", "http://127.0.0.1:62438")
    assert DshEmbedConfig.from_environment().origin == "http://127.0.0.1:62438"


@pytest.mark.parametrize("origin", [
    "https://example.com:443", "http://127.0.0.1", "http://127.0.0.1:70000",
])
def test_dsh_embed_rejects_non_loopback_or_ambiguous_origin(origin):
    with pytest.raises(ValueError):
        DshEmbedConfig(origin)
