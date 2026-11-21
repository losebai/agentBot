"""显式登记内置插件，配置校验不会执行工厂或加载消息入口。"""

from agent_bot import __version__
from agent_bot.plugins.bilibili.prompts import PLUGIN_USAGE_PROMPT as BILIBILI_USAGE_PROMPT
from agent_bot.plugins.comfy.prompts import PLUGIN_USAGE_PROMPT as COMFY_USAGE_PROMPT
from agent_bot.plugins.contracts import ApplicationPlugin, BuiltinPlugin, PluginMetadata
from agent_bot.plugins.gpt_sovits.prompts import PLUGIN_USAGE_PROMPT as GPT_SOVITS_USAGE_PROMPT
from agent_bot.plugins.qqbot.prompts import PLUGIN_USAGE_PROMPT as QQBOT_USAGE_PROMPT
from agent_bot.plugins.stickers.prompts import PLUGIN_USAGE_PROMPT as STICKERS_USAGE_PROMPT

QQBOT_METADATA = PluginMetadata(
    "qqbot",
    "QQBot",
    __version__,
    "通过 NapCatQQ / OneBot V11 提供 QQ 消息与工具能力",
    QQBOT_USAGE_PROMPT,
)


def _qqbot_factory() -> ApplicationPlugin:
    """只有启用 QQBot 时才导入它的生命周期实现。"""
    from agent_bot.plugins.qqbot.plugin import QQBotPlugin

    return QQBotPlugin()


BILIBILI_METADATA = PluginMetadata(
    'bilibili', 'B站', __version__, '扫码登录、视频投稿、按需回复评论和登录检测',
    BILIBILI_USAGE_PROMPT,
)


def _bilibili_factory() -> ApplicationPlugin:
    """只有明确启用 B 站时才导入专属生命周期。"""
    from agent_bot.plugins.bilibili.plugin import BilibiliPlugin

    return BilibiliPlugin()


COMFY_METADATA = PluginMetadata(
    "comfy", "ComfyUI", __version__, "本地 ComfyUI 连接、工作流管理与图片视频生成",
    COMFY_USAGE_PROMPT,
)


def _comfy_factory() -> ApplicationPlugin:
    """只有启用 Comfy 时才导入它的客户端与生命周期。"""
    from agent_bot.plugins.comfy.plugin import ComfyPlugin

    return ComfyPlugin()


STICKERS_METADATA = PluginMetadata(
    "stickers", "表情包", __version__, "上传表情包、自定义标签、独立视觉识别和聊天语境检索发送",
    STICKERS_USAGE_PROMPT,
)


def _stickers_factory() -> ApplicationPlugin:
    """只有显式启用表情插件才加载独立图库及视觉服务。"""
    from agent_bot.plugins.stickers.plugin import StickersPlugin

    return StickersPlugin()


GPT_SOVITS_METADATA = PluginMetadata(
    "gpt_sovits", "GPT-SoVITS", __version__, "固定音色语音合成与对话音频工具",
    GPT_SOVITS_USAGE_PROMPT,
)


def _gpt_sovits_factory() -> ApplicationPlugin:
    """只有启用 GPT-SoVITS 时才加载语音客户端和生命周期。"""
    from agent_bot.plugins.gpt_sovits.plugin import GptSoVitsPlugin

    return GptSoVitsPlugin()


BUILTIN_PLUGINS = (
    # Comfy 与 GPT-SoVITS 先启动，QQ 才能借用完整媒体服务；退出顺序相反。
    BuiltinPlugin(COMFY_METADATA, _comfy_factory),
    BuiltinPlugin(GPT_SOVITS_METADATA, _gpt_sovits_factory),
    BuiltinPlugin(QQBOT_METADATA, _qqbot_factory),
    BuiltinPlugin(BILIBILI_METADATA, _bilibili_factory),
    BuiltinPlugin(STICKERS_METADATA, _stickers_factory),
)
BUILTIN_PLUGIN_IDS = frozenset(plugin.metadata.id for plugin in BUILTIN_PLUGINS)
