"""QQ 回复的 JSON 正文解码与纯文本分条，不改变模型工具调用协议。"""

import json
import re
from typing import TYPE_CHECKING

from agent_bot.ai.chat_errors import ChatAiProtocolError
from agent_bot.services.reply_text import clean_internal_reply_text, strip_qq_reply_time_prefix

if TYPE_CHECKING:
    from agent_bot.config import RuntimeConfig

DEFAULT_MULTI_REPLY_PROMPT = (
    "按自然聊天语义决定是否分成多条消息；简短回答只用一条，不为凑数拆句。"
    "每条应表达完整意思，不拆断代码块、引用或列表，不重复内容，不输出内部过程。"
)
# 历史占位符会在正文清理时剥离；生成阶段必须说明真正的附件投递入口。
_MATERIAL_DELIVERY_PROMPT = (
    "\n[QQ 历史素材投递规则]\n"
    "历史中的[图片 素材ID=… 名称=…]和[文件 素材ID=… 名称=…]是记录标记，"
    "不是可发送附件，不要复制到最终正文。material_search只检索元数据，不会发送。"
    "用户要看或重发已有图片时，须在授权范围内查到真实ID后逐张调用material_get，"
    "图片才会进入当前回复的发送队列；发送原文件使用已授权的file_send。"
    "工具未调用成功时不能声称已发出；加入队列也不等于平台确认送达。"
)
PLAIN_REPLY_PROMPT = (
    "[QQ 单条回复协议]\n"
    "本轮最终聊天回复直接输出可发送的正文，以本轮协议为准。"
    "不要为整条回复添加 JSON 字符串、数组、对象、花括号或首尾引号包装。"
    "唯一例外：决定不回复时只输出 []，表示沉默；不要用空白或空字符串代替。"
    "正文中必要的引用、代码和用户要求展示的数据格式照常保留。"
    "工具调用仍使用原生工具协议，不把工具参数写成最终回复。"
) + _MATERIAL_DELIVERY_PROMPT


def build_multi_reply_prompt(config: "RuntimeConfig") -> str:
    """在表达规则后固定 JSON 正文边界，区别可发送内容和上下文元数据。"""
    return (
        f"{config.chat_multi_reply_prompt}\n\n"
        "[QQ 多条回复协议]\n"
        "最终回复正文只输出一个标准 JSON 字符串数组，每个元素对应一条非空消息。"
        "不要为每条消息分别输出一个 JSON，也不要连续输出多个数组或对象。"
        f"消息数量为 1 至 {config.chat_multi_reply_max_messages} 条。"
        '例如：["第一条消息", "第二条消息"]；单条也使用 ["回答正文"]。'
        "决定不回复时只输出空数组 []，表示沉默，不生成空字符串消息。"
        "数组之外不得输出说明、Markdown 代码块围栏或其他文字。"
        "数组元素只包含可直接发送的聊天正文，不要生成或照抄消息来源时间标签、"
        "[AT ...] 提醒、发言人前缀或素材标记。历史消息带有这些标记也不得模仿；"
        "消息时间由宿主在后续上下文中添加。"
        "工具调用保持原工具协议；该数组不是工具参数，不要把工具轮的解释当成最终回复。"
    ) + _MATERIAL_DELIVERY_PROMPT


def _split_plain_reply(text: str) -> tuple[str, ...]:
    """按非空行分条，围栏代码块内的换行保留原样。"""
    parts: list[str] = []
    block: list[str] = []
    fence = ""
    for line in text.splitlines(keepends=True):
        match = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            block.append(line)
            if (match and match[1].startswith(fence) and not match[2].strip()):
                parts.append("".join(block).rstrip())
                block.clear()
                fence = ""
        elif match and (match[1][0] == "~" or "`" not in match[2]):
            fence = match[1]
            block.append(line)
        elif line.strip():
            parts.append(line.strip())
    if block:
        parts.append("".join(block).rstrip())
    return tuple(parts)


def parse_multi_reply(text: str, maximum: int) -> tuple[str, ...]:
    """按 JSON 或纯文本分条，识别数组前的时间标签并将超限正文并入尾条。"""
    messages = []
    is_plain_text = False
    decoder = json.JSONDecoder()
    remaining = text.lstrip()
    without_time = strip_qq_reply_time_prefix(remaining)
    if without_time.startswith("["):
        remaining = without_time
    try:
        while True:
            # raw_decode 保留文档边界，避免两个完整 JSON 被误当成一条普通正文。
            value, end = decoder.raw_decode(remaining)
            if isinstance(value, list):
                messages.extend(value)
            elif (isinstance(value, dict) and value.keys() == {"消息内容"}
                  and isinstance(value["消息内容"], str)):
                # 与单条模式已支持的模型包装一致，只识别明确的消息字段。
                messages.append(value["消息内容"])
            else:
                messages.append(value)
            remaining = remaining[end:].lstrip()
            if not remaining:
                break
    except (ValueError, RecursionError):
        # 只有完整解析所有文档才采用分条结果，避免尾部普通正文被丢弃。
        messages = [text]
        is_plain_text = True
    if messages == []:
        return ()
    if all(isinstance(item, str) for item in messages):
        # 在生成持久化正文和分段之前使用同一结果，避免投递时改写造成来源不一致。
        cleaned = tuple(clean_internal_reply_text(item) for item in messages)
        if is_plain_text:
            cleaned = _split_plain_reply(cleaned[0])
        if cleaned and all(item.strip() for item in cleaned):
            if len(cleaned) <= maximum:
                return cleaned
            tail_start = maximum - 1
            tail = "\n".join(part.strip() for part in cleaned[tail_start:])
            return (*cleaned[:tail_start], tail)
    raise ChatAiProtocolError(
        "多条回复须包含至少一条消息，且每条均须为非空字符串",
        error_code="CHAT_MULTI_REPLY_INVALID",
    )


def is_silent_reply(text: str) -> bool:
    """只接受完整 JSON 空数组作为沉默信号，空白或包裹该字符的正文不是沉默。"""
    try:
        return json.loads(text) == []
    except (ValueError, RecursionError):
        return False


def join_reply_array(text: str) -> str:
    """关闭分条时解码消息包装；兼容花括号包单个字符串，保留真实对象和正文引用。"""
    try:
        messages = json.loads(text)
    except (ValueError, RecursionError):
        stripped = text.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            # 已确认的 {"正文"} 并非 JSON 对象；内部必须完整解析为单个字符串。
            # 不用 strip('{}\"')，避免损坏正文中的花括号、转义或真实键值结构。
            stripped = stripped[1:-1].strip()
            try:
                message = json.loads(stripped)
            except (ValueError, RecursionError):
                pass
            else:
                return message if isinstance(message, str) else text
        # 中文引号不是 JSON；只识别整条单对包装，避免改写“甲”与“乙”等正文引用。
        if (stripped.startswith("“") and stripped.endswith("”")
                and not any(mark in stripped[1:-1] for mark in ("“", "”"))):
            return stripped[1:-1]
        # 此模式允许自由文本，解析失败不是协议错误，继续使用原有普通回复规则。
        return text
    if isinstance(messages, str):
        # 人设允许单条 JSON 字符串，解析一层即可恢复换行，不能再替换正文中的反斜杠。
        return messages
    if (isinstance(messages, dict) and messages.keys() == {"消息内容"}
            and isinstance(messages["消息内容"], str)):
        # 兼容已出现的模型包装；只取明确的单个文本字段，不递归解码或猜测其他对象。
        return messages["消息内容"]
    if isinstance(messages, list) and all(isinstance(message, str) for message in messages):
        return "".join(messages)
    return text
