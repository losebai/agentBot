"""有界发现 MCP 工具，转换文本和经过真实解码校验的图片结果。"""

import asyncio
import base64
import binascii

from mcp import types

from agent_bot.agent.contracts import MAX_MCP_TOOLS, ToolDefinition, ToolResult
from agent_bot.agent.errors import AgentError, ToolResultRejectedError
from agent_bot.agent.mcp.diagnostics import remote_error_content
from agent_bot.agent.tools.schema import ToolSchema, bounded_json
from agent_bot.media.config import MAX_IMAGE_BYTES, MAX_IMAGES, MAX_TOTAL_IMAGE_BYTES
from agent_bot.media.errors import MediaError
from agent_bot.media.inputs import ImagePreparer

# 管理目录允许先展示较大的工具集合，执行期仍按 32 项预算收紧。
MAX_MCP_CATALOG_TOOLS = 256
MAX_MCP_PROMPTS = 64
MAX_MCP_PROMPT_TEXT = 16000


async def discover(session, server, remaining, *, catalog=False):
    """按白名单校验结构，仅已配置搜索入口或声明只读的工具允许并发调度。"""
    maximum = MAX_MCP_CATALOG_TOOLS if catalog else MAX_MCP_TOOLS
    cursor, seen, tools = None, set(), []
    for _ in range(10):
        result = await asyncio.wait_for(
            session.list_tools(
                params=types.PaginatedRequestParams(cursor=cursor) if cursor else None
            ),
            min(server.timeout_seconds, remaining()),
        )
        for item in result.tools:
            if "*" not in server.allowed_tools and item.name not in server.allowed_tools:
                continue
            if len(item.description or "") > (16000 if catalog else 2000):
                raise AgentError("AGENT_TOOL_SCHEMA_INVALID", status_code=422)
            tool = ToolDefinition(
                name=item.name,
                description=item.description or "",
                usage_prompt=server.usage_prompt,
                usage_group=f"mcp:{server.code}",
                input_schema=item.input_schema,
                source="mcp",
                parallel_safe=(
                    item.name == server.search_tool
                    or (item.annotations is not None and item.annotations.read_only_hint is True)
                ),
            )
            if catalog:
                # 管理员需能看到尚不兼容的工具才能将其关闭；展示不能触发 schema 引用解析。
                bounded_json(tool.input_schema)
            else:
                ToolSchema.validate_definition(tool)
            if any(existing.name == tool.name for existing in tools):
                raise AgentError("AGENT_TOOL_NAME_CONFLICT", status_code=409)
            tools.append(tool)
            if len(tools) > maximum:
                raise AgentError(
                    "AGENT_MCP_DISCOVERY_LIMIT" if catalog else "AGENT_MCP_TOOL_LIMIT",
                    status_code=422,
                )
        cursor = result.next_cursor
        if not cursor:
            if not tools and not catalog:
                raise AgentError("AGENT_TOOL_UNAVAILABLE", status_code=503)
            return tuple(tools)
        if cursor in seen:
            raise AgentError("AGENT_MCP_DISCOVERY_LIMIT", status_code=422)
        seen.add(cursor)
    raise AgentError("AGENT_MCP_DISCOVERY_LIMIT", status_code=422)


async def discover_prompts(session, server, remaining):
    """发现远程 MCP Prompt，并将可直接获取的消息整理为 Markdown 上下文。"""
    cursor, seen, prompts = None, set(), []
    for _ in range(10):
        result = await asyncio.wait_for(
            session.list_prompts(
                params=types.PaginatedRequestParams(cursor=cursor) if cursor else None
            ),
            min(server.timeout_seconds, remaining()),
        )
        prompts.extend(result.prompts)
        if len(prompts) > MAX_MCP_PROMPTS:
            raise AgentError("AGENT_MCP_DISCOVERY_LIMIT", status_code=422)
        cursor = result.next_cursor
        if not cursor:
            break
        if cursor in seen:
            raise AgentError("AGENT_MCP_DISCOVERY_LIMIT", status_code=422)
        seen.add(cursor)
    else:
        raise AgentError("AGENT_MCP_DISCOVERY_LIMIT", status_code=422)

    sections = []
    for prompt in prompts:
        result = await asyncio.wait_for(
            session.get_prompt(prompt.name, arguments={}, allow_input_required=True),
            min(server.timeout_seconds, remaining()),
        )
        lines = [f"### 原生 Prompt：`{prompt.name}`"]
        if prompt.title:
            lines.append(f"标题：{prompt.title}")
        if prompt.description:
            lines.append(f"描述：{prompt.description}")
        arguments = prompt.arguments or ()
        if arguments:
            lines.append("参数：")
            lines.extend(
                f"- `{argument.name}`：{argument.description or ''}"
                f"{'[必填]' if argument.required else ''}"
                for argument in arguments
            )
        if getattr(result, "messages", None):
            lines.append("消息：")
            for message in result.messages:
                if not isinstance(message.content, types.TextContent):
                    raise AgentError("AGENT_MCP_PROTOCOL_ERROR", status_code=502)
                text = message.content.text
                if len(text) > MAX_MCP_PROMPT_TEXT:
                    raise AgentError("AGENT_TOOL_SCHEMA_INVALID", status_code=422)
                lines.append(f"- **{message.role}**：{text}")
        elif getattr(result, "result_type", "complete") == "input_required":
            lines.append("消息：需要调用方提供参数后才能获取。")
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def convert_result(call, result):
    """图片原件与模型副本独立保留；错误仅留有限诊断，正文受执行图总预算限制。"""
    if not isinstance(result, types.CallToolResult):
        raise ToolResultRejectedError("AGENT_MCP_RESULT_UNSUPPORTED")
    if result.is_error:
        # 只保留分类和状态码，防止原始错误中的凭据进入模型与执行记录。
        return ToolResult(
            call_id=call.call_id,
            name=call.name,
            content=remote_error_content(result),
            is_error=True,
        )
    if any(
        not isinstance(item, (types.TextContent, types.ImageContent)) for item in result.content
    ):
        raise ToolResultRejectedError("AGENT_MCP_RESULT_UNSUPPORTED")
    image_blocks = [item for item in result.content if isinstance(item, types.ImageContent)]
    if len(image_blocks) > MAX_IMAGES:
        raise ToolResultRejectedError("MEDIA_TOO_MANY_IMAGES", status_code=422)
    images, total = [], 0
    for item in image_blocks:
        if len(item.data) > (MAX_IMAGE_BYTES + 2) // 3 * 4:
            raise ToolResultRejectedError("MEDIA_TOO_LARGE", status_code=413)
        try:
            data = base64.b64decode(item.data, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ToolResultRejectedError("MEDIA_INVALID_IMAGE", status_code=422) from error
        total += len(data)
        if total > MAX_TOTAL_IMAGE_BYTES:
            raise ToolResultRejectedError("MEDIA_TOO_LARGE", status_code=413)
        try:
            images.append(ImagePreparer().prepare(data, item.mime_type))
        except MediaError as error:
            raise ToolResultRejectedError(error.code, status_code=error.status_code) from error
    try:
        content = (
            bounded_json(result.structured_content, maximum=None)
            if result.structured_content is not None
            else "\n".join(
                item.text for item in result.content if isinstance(item, types.TextContent)
            )
        )
    except AgentError as error:
        raise ToolResultRejectedError(error.code, status_code=error.status_code) from error
    return ToolResult(
        call_id=call.call_id, name=call.name, content=content,
        images=tuple(image.model_image for image in images), image_outputs=tuple(images),
    )
