"""真实回环协议验证同一 MCP 会话的并行 RPC、只读元数据和取消回收。"""

import asyncio
import json

import pytest

from agent_bot.agent.contracts import ExecutionAuthority, McpCreate, ToolCall
from agent_bot.agent.mcp.client import McpConnector
from agent_bot.agent.mcp.credentials import McpCredentials
from agent_bot.agent.tools.runtime import ToolRuntime

from .mcp_server import peer
from .test_mcp import server
from .test_parallel_tools import BatchProvider, calls
from .test_service import request, service_for


@pytest.mark.parametrize("transport", ["streamable", "sse"])
async def test_same_mcp_session_runs_four_queries_together(transport):
    """同一服务的四项 RPC 均在返回前到达屏障，结果与调用 ID 逐项匹配。"""
    release = asyncio.Event()

    def response(params):
        """原样回显各项查询参数，发现共用 future 或乱序匹配错误。"""
        return {"content": [{"type": "text", "text": params["arguments"]["query"]}]}

    async with peer(
        call_wait=release, tool_result=response,
        sse_async_calls=True,
        tool_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    ) as (url, state):
        connector = McpConnector(McpCredentials(), reuse_connections=True)
        try:
            async with connector.open(
                (server(url, transport, search_tool="lookup"),), remaining=lambda: 5,
            ) as connection:
                worker = connection.workers[0]
                assert connection.tools[0].parallel_safe
                assert "parallel_safe" not in connection.tools[0].model_dump()
                task = asyncio.gather(*(connection.call(ToolCall(
                    call_id=str(index), name="lookup", arguments={"query": f"query-{index}"},
                )) for index in range(4)))
                try:
                    received = [await asyncio.wait_for(state["calls_entered"].get(), 2)
                                for _ in range(4)]
                    assert {value["arguments"]["query"] for value in received} == {
                        f"query-{index}" for index in range(4)
                    }
                    release.set()
                    results = await asyncio.wait_for(task, 3)
                finally:
                    release.set()
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                assert [result.content for result in results] == [
                    f"query-{index}" for index in range(4)
                ]
                assert [result.call_id for result in results] == [str(i) for i in range(4)]
                assert not worker.calls and not worker.pending
            assert state["calls"].count("initialize") == 1
            assert state["calls"].count("tools/list") == 1
            assert not worker.task.done()
        finally:
            release.set()
            await connector.aclose()
        assert worker.task.done()


@pytest.mark.parametrize("configured,annotation,expected", [
    (False, None, False), (False, False, False), (False, True, True),
    (True, None, True), (True, False, True),
])
async def test_mcp_parallel_metadata_does_not_guess_from_tool_name(
    configured, annotation, expected,
):
    """仅宿主已配置的搜索或远端明确声明的只读工具启用并发，不按名字猜测桌面动作。"""
    async with peer(tool_annotations=(
        {"readOnlyHint": annotation} if annotation is not None else None
    )) as (url, state):
        async with McpConnector(McpCredentials()).open(
            (server(url, search_tool="lookup" if configured else None),), remaining=lambda: 5,
        ) as connection:
            assert connection.tools[0].parallel_safe is expected
            assert "parallel_safe" not in json.dumps(connection.tools[0].model_dump())
        assert "tools/call" not in state["calls"]


@pytest.mark.parametrize("transport", ["streamable", "sse"])
async def test_cancel_parallel_mcp_calls_closes_all_owned_rpcs(transport):
    """同批取消共用一次连接关闭任务，所有 RPC 在连接归还前退出且不重放。"""
    release = asyncio.Event()
    worker = None
    async with peer(call_wait=release, sse_async_calls=True) as (url, state):
        connector = McpConnector(McpCredentials(), reuse_connections=True)

        async def execute():
            """持有真实连接作用域，取消覆盖并发调用和连接池归还。"""
            nonlocal worker
            async with connector.open((server(url, transport),), remaining=lambda: 5) as connection:
                worker = connection.workers[0]
                await asyncio.gather(*(connection.call(ToolCall(
                    call_id=str(index), name="lookup", arguments={},
                )) for index in range(4)))

        task = asyncio.create_task(execute())
        try:
            for _ in range(4):
                await asyncio.wait_for(state["calls_entered"].get(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 3)
            assert worker.task.done() and not worker.calls and not worker.pending
            assert state["calls"].count("tools/call") == 4
            assert not connector._workers
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await connector.aclose()


@pytest.mark.parametrize("transport", ["streamable", "sse"])
async def test_agent_graph_executes_same_service_searches_concurrently(
    agent_database, agent_params, seeded_model, transport,
):
    """从真实 Agent 服务到 MCP 连接的完整链路并发，而非仅在某一层启动空任务。"""
    release = asyncio.Event()
    async with peer(call_wait=release, sse_async_calls=True) as (url, state):
        connector = McpConnector(McpCredentials(), reuse_connections=True)
        service = service_for(agent_database, agent_params, tools=ToolRuntime(connector),
                              maximum_tool_calls=4)
        service.providers["openai-chat"] = BatchProvider(calls(4))
        await service.catalog.create_mcp(McpCreate(
            code="docs", name="离线搜索", endpoint=url + (
                "/mcp" if transport == "streamable" else "/sse"
            ), transport=transport, enabled=True, allowed_tools=("lookup",), search_tool="lookup",
        ))
        task = asyncio.create_task(service.complete(
            request().model_copy(update={"mcp_services": ("docs",)}),
            ExecutionAuthority(entry="admin"),
        ))
        try:
            for _ in range(4):
                await asyncio.wait_for(state["calls_entered"].get(), 3)
            release.set()
            result = await asyncio.wait_for(task, 3)
            assert result.record_saved and result.content == "已汇总查询结果"
            steps = (await service.records.list_steps(result.execution_id, limit=100)).items
            results = [step for step in steps if step.kind == "tool_result"]
            assert {step.call_id for step in results} == {"0", "1", "2", "3"}
            assert all(step.status == "completed" for step in results)
            assert state["calls"].count("initialize") == 1
            assert state["calls"].count("tools/call") == 4
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await service.aclose()
            await connector.aclose()
