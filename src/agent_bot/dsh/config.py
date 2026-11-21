"""读取独立的 DSH 页面配置，不写入机器人运行配置或数据库。"""

import os
import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DshEmbedConfig:
    """只授权一个本机 DSH 来源嵌入，不提供登录或机器调用权限。"""

    origin: str

    def __post_init__(self) -> None:
        """验证来源后才能写进 CSP；端口变化需要重新配置。"""
        match = re.fullmatch(
            r"https?://(?:127\.0\.0\.1|localhost|\[::1\]):([1-9][0-9]{0,4})", self.origin,
        )
        if not match or int(match[1]) > 65535:
            raise ValueError("DSH origin must be a loopback HTTP(S) origin with an explicit port")

    @classmethod
    def from_environment(cls) -> "DshEmbedConfig | None":
        """只有显式开启才读取配置，不影响未启用的部署。"""
        if os.environ.get("AGENT_BOT_DSH_EMBED_ENABLED") != "1":
            return None
        return cls(os.environ.get("AGENT_BOT_DSH_EMBED_ORIGIN", ""))
