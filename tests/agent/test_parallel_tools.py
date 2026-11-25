"""通过真实执行图、流确认和离线归档验证并发查询及副作用屏障。"""

import asyncio
import json

import pytest

from agent_bot.agent.contracts import (
    ExecutionAuthority,
    ModelEvent,
    ModelTurn,
    ToolCall,
    ToolDefinition,
    ToolResult,
)
from agent_bot.agent.errors import AgentError, ToolResultRejectedError
from agent_bot.agent.prompting import PARALLEL_QUERY_INSTRUCTION

from .test_engine import Provider, Tools
from .test_service import request, service_for


class BatchProvider(Provider):
    """同轮提交独立调用，下一轮仅检查按协议归并的真实结果并输出正文。"""

    def __init__(self, calls):
        """固定调用身份，避免测试模型生成额外批次或重复副作用。"""
        super().__init__()
        self.batch = calls

    async def stream_turn(self, call):
        """只替换模型端口，不替换图调度、工具确认或记录逻辑。"""
        self.calls.append(call)
        if len(self.calls) == 1:
            assert PARALLEL_QUERY_INSTRUCTION in call.messages[0].text
            yield ModelEvent(kind="turn_end", turn=ModelTurn(model="actual", calls=self.batch))
        else:
            results = [message.tool_result for message in call.messages if message.tool_result]
            assert [result.call_id for result in results] == [item.call_id for item in self.batch]
            if call.final_only:
                assert PARALLEL_QUERY_INSTRUCTION not in call.messages[0].text
            yield ModelEvent(kind="text_delta", delta="已汇总查询结果")
            yield ModelEvent(kind="turn_end", turn=ModelTurn(
                model="actual", content="已汇总查询结果",
            ))


class QueryTools(Tools):
    """查询显式标为可并发，写入工具沿用缺省顺序语义。"""

    definitions = (
        ToolDefinition(name="lookup", source="mcp", input_schema={"type": "object"},
                       parallel_safe=True),
        ToolDefinition(name="write", source="mcp", input_schema={"type": "object"}),
    )


def calls(count):
    """为每项工具生成唯一 ID，验证乱序返回时身份不混淆。"""
    return tuple(ToolCall(call_id=str(i), name="lookup", arguments={}) for i in range(count))


async def test_parallel_queries_overlap_and_preserve_protocol_order(
    agent_database, agent_params, seeded_model,
):
    """四项查询同时到达屏障，乱序返回后归档准确，后续模型仍按原调用顺序接收。"""
    entered = [asyncio.Event() for _ in range(6)]
    release = [asyncio.Event() for _ in range(6)]
    recorded = [asyncio.Event() for _ in range(6)]
    active, peak, order, events = set(), [0], [], []

    class ControlledTools(QueryTools):
        """只读调用在显式屏障等待，串行实现无法满足四项同时进入。"""

        async def call(self, call):
            """检查开始记录已提交，随后占用查询槽直至测试放行。"""
            saved = agent_database.connection.execute(
                "SELECT call_id FROM agent_bot_agent_step WHERE kind='tool_start'"
            ).fetchall()
            assert call.call_id in {row[0] for row in saved}
            index = int(call.call_id)
            self.invoked.append(call.call_id)
            active.add(index)
            peak[0] = max(peak[0], len(active))
            entered[index].set()
            try:
                await release[index].wait()
                return ToolResult(call_id=call.call_id, name=call.name, content=f"结果{index}")
            finally:
                active.remove(index)

    tools = ControlledTools()
    service = service_for(agent_database, agent_params, tools=tools, maximum_tool_calls=6)
    service.providers["openai-chat"] = BatchProvider(calls(6))

    async def consume():
        """消费真实事件，只有结果已归档并输出后才允许下一项乱序完成。"""
        async for event in service.stream(
            request(), ExecutionAuthority(entry="admin", allowed_tools=("lookup",)),
        ):
            events.append(event)
            if event.kind == "tool_result":
                order.append(event.call_id)
                recorded[int(event.call_id)].set()

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in entered[:4])), 3)
        assert not entered[4].is_set() and not entered[5].is_set()
        for index in (3, 2, 1, 0):
            release[index].set()
            await asyncio.wait_for(recorded[index].wait(), 3)
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in entered[4:])), 3)
        for index in (5, 4):
            release[index].set()
            await asyncio.wait_for(recorded[index].wait(), 3)
        await asyncio.wait_for(task, 3)
    finally:
        for event in release:
            event.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert peak[0] == 4 and not active
    assert order == ["3", "2", "1", "0", "5", "4"]
    assert tools.invoked == [str(index) for index in range(6)]
    assert events[-1].kind == "done" and events[-1].metadata.record_saved
    assert service.active == tools.active == 0
    assert len({event.sequence for event in events}) == len(events)


@pytest.mark.parametrize("maximum", [1, 3, 5])
async def test_parallel_queries_reserve_budget_before_starting(
    agent_database, agent_params, seeded_model, maximum,
):
    """批量请求不能超用总额度，未执行项仍补齐协议结果，避免丢失 tool_call_id。"""
    tools = QueryTools()
    service = service_for(agent_database, agent_params, tools=tools, maximum_tool_calls=maximum)
    service.providers["openai-chat"] = BatchProvider(calls(6))
    result = await service.complete(
        request(), ExecutionAuthority(entry="admin", allowed_tools=("lookup",)),
    )
    assert tools.invoked == [str(index) for index in range(maximum)]
    steps = (await service.records.list_steps(result.execution_id, limit=100)).items
    results = [step for step in steps if step.kind == "tool_result"]
    assert len(results) == 6
    assert sum(step.summary == "AGENT_TOOL_LIMIT" for step in results) == 6 - maximum


@pytest.mark.parametrize("failure,code", [
    (None, "AGENT_TOOL_FAILED"),
    (TimeoutError("private upstream payload"), "AGENT_TOOL_TIMEOUT"),
    (AgentError("AGENT_MCP_UNAVAILABLE", status_code=503), "AGENT_MCP_UNAVAILABLE"),
    (RuntimeError("private upstream payload"), "AGENT_TOOL_FAILED"),
    (ToolResultRejectedError("MEDIA_INVALID_IMAGE", status_code=422), "MEDIA_INVALID_IMAGE"),
])
@pytest.mark.parametrize("maximum", [4, 5])
async def test_failed_parallel_query_does_not_discard_other_results(
    agent_database, agent_params, seeded_model, failure, code, maximum,
):
    """单项错误或异常均交回下一模型轮，保留同批成功结果、额度和一次执行语义。"""
    class MixedTools(QueryTools):
        """仅第二项返回明确错误，其余查询返回可用资料。"""

        async def call(self, call):
            """分别模拟业务错误、超时和异常，不连接外部服务。"""
            self.invoked.append(call.call_id)
            if call.call_id == "1" and failure is not None:
                raise failure
            return ToolResult(call_id=call.call_id, name=call.name, content="资料或错误",
                              is_error=call.call_id == "1")

    tools = MixedTools()
    service = service_for(agent_database, agent_params, tools=tools, maximum_tool_calls=maximum)
    service.providers["openai-chat"] = BatchProvider(calls(4))
    result = await service.complete(request(), ExecutionAuthority(entry="admin"))
    steps = (await service.records.list_steps(result.execution_id, limit=100)).items
    results = {step.call_id: step.status for step in steps if step.kind == "tool_result"}
    assert results == {"0": "completed", "1": "failed", "2": "completed", "3": "completed"}
    assert tools.invoked == ["0", "1", "2", "3"] and result.record_saved

    provider = service.providers["openai-chat"]
    assert len(provider.calls) == 2 and provider.calls[-1].final_only is (maximum == 4)
    feedback = [message.tool_result for message in provider.calls[-1].messages
                if message.tool_result]
    assert [item.is_error for item in feedback] == [False, True, False, False]
    failed = next(step for step in steps if step.kind == "tool_result" and step.call_id == "1")
    assert failed.summary == code and "private upstream payload" not in feedback[1].content
    if failure is not None:
        assert json.loads(feedback[1].content)["error"]["code"] == code
    run = (await service.records.list_runs()).items[0]
    assert run.status == "completed" and run.error_code is None


async def test_write_tool_waits_for_queries_and_blocks_later_queries(
    agent_database, agent_params, seeded_model,
):
    """读、写、读的批次边界保持原顺序，不能把搜索提到修改前或并发执行写入。"""
    before, active, written = set(), set(), []
    ready, release = asyncio.Event(), asyncio.Event()

    class ControlledTools(QueryTools):
        """写入只记录到列表，测试不操作外部服务或真实文件。"""

        async def call(self, call):
            """前两项查询同时进入后才放行，写入及后续查询均检查屏障。"""
            if call.name == "write":
                assert not active and before == {"0", "1"}
                written.append(call.call_id)
            elif call.call_id == "3":
                assert written == ["2"]
            else:
                active.add(call.call_id)
                if len(active) == 2:
                    ready.set()
                await release.wait()
                active.remove(call.call_id)
                before.add(call.call_id)
            self.invoked.append(call.call_id)
            return ToolResult(call_id=call.call_id, name=call.name, content="完成")

    tools = ControlledTools()
    service = service_for(agent_database, agent_params, tools=tools, maximum_tool_calls=4)
    batch = (*calls(2), ToolCall(call_id="2", name="write", arguments={}),
             ToolCall(call_id="3", name="lookup", arguments={}))
    service.providers["openai-chat"] = BatchProvider(batch)
    task = asyncio.create_task(service.complete(
        request(), ExecutionAuthority(entry="admin", allowed_tools=("lookup", "write")),
    ))
    try:
        await asyncio.wait_for(ready.wait(), 3)
        assert not written
        release.set()
        await asyncio.wait_for(task, 3)
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert tools.invoked[-2:] == ["2", "3"] and tools.active == 0


@pytest.mark.parametrize("interruption", ["cancel", "rejected"])
async def test_parallel_interruption_joins_every_call_and_records_each_outcome(
    agent_database, agent_params, seeded_model, interruption,
):
    """所有在途项分别归档；已返回的响应拒绝与尚未确认的调用结果不能混淆。"""
    entered = [asyncio.Event() for _ in range(4)]
    closed = set()
    fail = asyncio.Event()

    class WaitingTools(QueryTools):
        """四项调用全部进入后触发取消或第一项响应校验失败。"""

        async def call(self, call):
            """finally 标记必须在工具上下文释放之前全部可见。"""
            self.invoked.append(call.call_id)
            entered[int(call.call_id)].set()
            try:
                if call.call_id == "0" and interruption == "rejected":
                    await fail.wait()
                    raise ToolResultRejectedError("MEDIA_INVALID_IMAGE", status_code=422)
                if interruption == "rejected":
                    await fail.wait()
                    return ToolResult(call_id=call.call_id, name=call.name, content="可用资料")
                await asyncio.Event().wait()
            finally:
                closed.add(call.call_id)

    tools = WaitingTools()
    service = service_for(agent_database, agent_params, tools=tools, maximum_tool_calls=4)
    service.providers["openai-chat"] = BatchProvider(calls(4))
    task = asyncio.create_task(service.complete(
        request(), ExecutionAuthority(entry="admin", allowed_tools=("lookup",)),
    ))
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in entered)), 3)
        if interruption == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            fail.set()
            result = await asyncio.wait_for(task, 3)
            assert result.content == "已汇总查询结果"
    finally:
        fail.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert closed == {"0", "1", "2", "3"}
    assert service.active == tools.active == 0
    run = (await service.records.list_runs()).items[0]
    results = {step.call_id: step for step in
               (await service.records.list_steps(run.execution_id)).items
               if step.kind == "tool_result"}
    assert set(results) == closed
    for call_id, result in results.items():
        rejected = interruption == "rejected" and call_id == "0"
        assert result.status == (
            "unknown" if interruption == "cancel" else "failed" if rejected else "completed"
        )
        if rejected or interruption == "cancel":
            assert result.result["outcome"] == ("result_rejected" if rejected else "unknown")
    assert run.status == ("cancelled" if interruption == "cancel" else "completed")
    assert len(tools.invoked) == 4
