"""用 LangGraph 调度模型、整批预检、有界并发查询和顺序副作用及最终收尾。"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import aclosing
from typing import TYPE_CHECKING, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent_bot.agent.contracts import (
    AgentCompletionMetadata,
    AgentEvent,
    ModelTurn,
    ToolCall,
    ToolResult,
    TurnMessage,
)
from agent_bot.agent.errors import AgentError, ToolResultRejectedError
from agent_bot.agent.prompting import AgentPromptBuilder
from agent_bot.agent.tools.langchain import LangChainTools
from agent_bot.agent.tools.schema import bounded_json
from agent_bot.ai.contracts import TokenUsage
from agent_bot.ai.errors import AiError
from agent_bot.services.llm_timing import record_timing
from agent_bot.services.reply_text import (
    contains_internal_material_reference,
    contains_tool_call_markup,
)
from agent_bot.services.request_deadline import remaining_timeout

if TYPE_CHECKING:
    from agent_bot.agent.engine import PreparedRun
    from agent_bot.ai.providers.langchain import LangChainProvider

# 单个执行最多同时发起四个只读调用，避免搜索批次挤占全部网络和数据库资源。
MAX_PARALLEL_TOOL_CALLS = 4
# 上下文超限时只保留预算的八成，给后续消息和工具回执留出增长空间。
_HISTORY_LOW_WATERMARK = 0.8


def _context_size(messages: list[TurnMessage], definitions) -> int:
    """按模型实际请求结构计算上下文字符数，保留工具协议和延续字段的开销。"""

    return sum(_message_size(message) for message in messages) + _definitions_size(definitions)


def _message_size(message: TurnMessage) -> int:
    """计算单条消息在模型协议中的字符开销，供预算检查和裁剪共用。"""

    return len(
        bounded_json(
            {**message.model_dump(), "continuation": message.continuation},
            maximum=None,
            depth=32,
        )
    )


def _definitions_size(definitions) -> int:
    """计算工具定义协议开销，避免裁剪历史时重复序列化整批 schema。"""

    return len(bounded_json([tool.model_dump() for tool in definitions], maximum=None))


def _trim_initial_history(
    messages: list[TurnMessage],
    protected: tuple[TurnMessage, ...],
    prompt: str,
    definitions,
    maximum: int,
) -> list[TurnMessage]:
    """为 Agent 固定提示和工具协议预留预算，超限时批量裁到低水位。"""

    protected_ids = {id(message) for message in protected}
    # 当前问题位于消息尾部；没有 current_context 标记的旧调用也必须保留它。
    if messages and messages[-1].role == "user":
        protected_ids.add(id(messages[-1]))
    candidates = [
        index
        for index, message in enumerate(messages)
        if id(message) not in protected_ids
        and message.history_request_id is not None
        and not message.current_context
        and message.role != "system"
    ]
    # 维护总量后一次性重建列表，避免每删一条都重新序列化整份历史；长会话复杂度
    # 从 O(n²) 降为 O(n)。实际消息顺序和协议字段不变，预算结果与 _context_size 一致。
    message_sizes = [_message_size(message) for message in messages]
    total = (
        _message_size(TurnMessage(role="system", text=prompt))
        + _definitions_size(definitions)
        + sum(message_sizes)
    )
    if total <= maximum:
        return messages
    low_watermark = max(1, int(maximum * _HISTORY_LOW_WATERMARK))
    removed: set[int] = set()
    for index in candidates:
        if total <= low_watermark:
            break
        total -= message_sizes[index]
        removed.add(index)
    if removed:
        messages[:] = [message for index, message in enumerate(messages) if index not in removed]
    return messages


class AgentState(TypedDict, total=False):
    """图状态只包含执行数据，凭据、连接及权限对象保存在请求闭包中。"""

    messages: list[TurnMessage]
    turn: int
    total: int
    seen: set[str]
    completed: ModelTurn
    usage: TokenUsage
    rejections: dict[str, ToolResult]
    image_queued: bool


def build_agent_graph(
    provider: LangChainProvider,
    prepared: PreparedRun,
    tools: LangChainTools,
    *,
    acknowledged: asyncio.Event | None = None,
) -> CompiledStateGraph:
    """各轮保留角色和宿主上下文，显式备用只接管模型节点，不重放工具或图状态。"""
    definitions = tools.bound.definitions
    parallel_names = {item.name for item in definitions if item.parallel_safe}
    emit_lock = asyncio.Lock()
    # 只合并固定系统前缀；尾部身份等可信状态保持原位，不能提前破坏历史缓存。
    prefix_size = 0
    for message in prepared.call.messages:
        if message.role != "system" or message.current_context:
            break
        prefix_size += 1
    system_messages = [m.text for m in prepared.call.messages[:prefix_size]]
    role = system_messages[0] if system_messages else ""
    system_context = "\n\n".join(system_messages[1:])
    initial = list(prepared.call.messages[prefix_size:])
    # 工具主题目录是当前授权数据而非工具定义，插入尾部身份状态之前。
    context_index = len(initial) - 1
    while context_index > 0 and initial[context_index - 1].current_context:
        context_index -= 1
    initial[context_index:context_index] = tools.bound.context_messages
    initial_prompt = AgentPromptBuilder.build(
        role,
        prepared.snapshot.skills,
        definitions,
        final_only=not definitions,
        habits=prepared.evolution_prompt,
        system_context=system_context,
    )
    usage_context_messages = tuple(
        TurnMessage(
            role="system", text=AgentPromptBuilder.normalize(text), context_label=label,
        )
        for label, text in tools.bound.usage_contexts
    )
    initial[0:0] = usage_context_messages
    initial = _trim_initial_history(
        initial,
        tools.bound.context_messages,
        initial_prompt,
        definitions,
        prepared.maximum_context_chars,
    )

    async def emit(kind: str, turn: int, **values) -> None:
        """并发调用串行发布事件，每项开始记录获确认后才允许执行实际工具。"""
        async with emit_lock:
            if acknowledged is not None:
                acknowledged.clear()
            get_stream_writer()(
                AgentEvent(
                    kind=kind, execution_id=prepared.execution_id, sequence=0, turn=turn, **values
                )
            )
            if acknowledged is not None:
                # 开始与结果共用确认门闩，锁避免不同调用误消费对方的保存确认。
                await acknowledged.wait()

    async def finish(turn: int, model: str, usage: TokenUsage) -> None:
        """模型回答或后台图片入队均以真实模型和累计用量完成父请求。"""
        await emit("done", turn, metadata=AgentCompletionMetadata(
            execution_id=prepared.execution_id, request_id=prepared.request.request_id,
            model=model, usage=usage, duration_ms=0, record_saved=False,
        ))

    def image_queued(call: ToolCall, result: ToolResult) -> bool:
        """只信任QQ本地绘图工具的成功入队回执，远端同名工具不能结束执行。"""
        if (
            prepared.authority.entry != "qq"
            or result.is_error
            or call.name
            not in {
                "image_generate",
                "local_workflow_generate_image",
                "local_workflow_generate_video",
            }
            # 本地绘图在 QQ 入口通过令牌承载，但来源已归类为 builtin；保留
            # chat 兼容旧的预置定义，media 仍专属于管理端即时附件。
            or not any(
                t.name == call.name and t.source in {"chat", "builtin"}
                for t in definitions
            )
        ):
            return False
        try:
            receipt = json.loads(result.content)
        except ValueError:
            return False
        return (isinstance(receipt, dict) and receipt.get("status") == "queued"
                and isinstance(receipt.get("task_id"), str) and bool(receipt["task_id"].strip()))

    async def model_node(state: AgentState, *, final_only: bool = False) -> AgentState:
        """模型接管和有界格式纠错仅重问当前轮，保留工具回执、授权和原总期限。"""
        turn = state.get("turn", 0) + 1
        # 工具回执会在每一轮追加到图状态；首轮整理不能覆盖后续累计增长。
        # 复制列表后再裁剪，避免修改闭包中的 initial，保证备用模型和收尾轮次
        # 仍从同一份固定上下文开始。历史消息本身带有 request_id，工具协议消息
        # 没有该标记，因此只会移除旧历史，不会拆散当前轮的调用与回执。
        base = list(state.get("messages", initial))
        prompt = AgentPromptBuilder.build(
            role, prepared.snapshot.skills, definitions, final_only=final_only,
            habits=prepared.evolution_prompt, system_context=system_context,
        )
        active_definitions = () if final_only else definitions
        if final_only:
            base = [message for message in base if message.context_label is None]
        base = _trim_initial_history(
            base,
            (),
            prompt,
            active_definitions,
            prepared.maximum_context_chars,
        )
        messages = [TurnMessage(role="system", text=prompt), *base]
        images = [
            image for message in messages
            for image in (
                *message.images,
                *(message.tool_result.images if message.tool_result else ()),
            )
        ]
        if len(images) > 8 or sum(image.source_size_bytes for image in images) > 20 * 1024 * 1024:
            raise AgentError("MEDIA_TOO_LARGE", status_code=413)
        size = _context_size(messages, active_definitions)
        if size > prepared.maximum_context_chars:
            raise AgentError("AGENT_CONTEXT_TOO_LARGE", status_code=422)
        call = prepared.call.model_copy(
            update={
                "messages": tuple(messages),
                "tools": () if final_only else definitions,
                "final_only": final_only,
                "timeout_seconds": remaining_timeout(prepared.request.timeout_seconds),
            }
        )
        markup_retry = False
        material_retry = False
        while True:
            router = prepared.model_router
            selected_provider = provider
            completed, text = None, ""
            attempt_started, attempt_status = time.monotonic(), "failed"
            first_text_ms = None
            try:
                try:
                    # 尝试从 model_start 前计时，包含服务保存开始记录及消费者背压。
                    # 备用重新发布该事件，让消费者清除失败模型的草稿。
                    await emit("model_start", turn)
                    call = call.model_copy(update={
                        "timeout_seconds": remaining_timeout(prepared.request.timeout_seconds),
                    })
                    if router:
                        # 工具首次返回图片时的配置校验也纳入明确备用模型的接管边界。
                        call = router.bind_call(call)
                        selected_provider = router.provider
                        # 仅移除本节点生成的首条系统提示，不能丢掉尾部可信身份状态。
                        base = list(call.messages[1:])
                    async with aclosing(selected_provider.stream_turn(call)) as stream:
                        async for event in stream:
                            if completed is not None:
                                raise AgentError("AGENT_MODEL_RESPONSE_INVALID")
                            if event.kind == "text_delta":
                                if event.delta and first_text_ms is None:
                                    first_text_ms = (time.monotonic() - attempt_started) * 1000
                                text += event.delta or ""
                                if len(text.encode()) > 1048576:
                                    raise AgentError("AGENT_MODEL_RESPONSE_TOO_LARGE")
                                await emit("text_delta", turn, delta=event.delta)
                            elif event.kind == "turn_end":
                                completed = event.turn
                    if completed is None or text != completed.content:
                        raise AgentError("AGENT_MODEL_RESPONSE_INVALID")
                    if (
                        not completed.calls
                        and contains_internal_material_reference(completed.content)
                    ):
                        if material_retry:
                            raise AgentError("AGENT_MODEL_RESPONSE_INVALID")
                        material_retry = True
                        # 素材占位符只供程序记录附件，不能由生成文字创建发送动作。
                        # 未调用 material_get 时重问一次，让模型选择真实读取或说明未发送。
                        feedback = TurnMessage(role="user", text=(
                            "[系统提示] 上一条正文包含仅供内部记录的历史素材占位符，"
                            "不会发送任何图片或文件。用户要求展示、查看或重发素材时，"
                            "必须先用 material_search 确认 ID，再对每张图片逐张调用"
                            " material_get(id)；不能用正文素材ID或占位符冒充附件。"
                            "同轮图片最多4张且合计不超过10MiB，超出时只读取可发送子集，"
                            "并如实说明其余图片未发送。"
                            + (
                                "本轮工具调用次数已用完，不能再调用工具；请删除占位符，"
                                "并如实说明图片尚未发送。"
                                if final_only else
                                "本轮工具权限和剩余额度保持不变，需要发送附件时请使用"
                                "原生工具调用协议；已经实际读取的附件不要重复读取。"
                            )
                        ))
                        size += len(bounded_json(feedback.model_dump(), maximum=None, depth=32))
                        if size > prepared.maximum_context_chars:
                            raise AgentError(
                                "AGENT_CONTEXT_TOO_LARGE", status_code=422,
                            )
                        base = [*base, feedback]
                        call = call.model_copy(update={"messages": (*call.messages, feedback)})
                        await emit(
                            "warning", turn,
                            code="AGENT_MATERIAL_REFERENCE_RETRIED",
                            message="正文把素材记录标记当作附件，已要求模型真实读取或改正",
                        )
                        continue
                    attempt_status = "completed"
                except (asyncio.CancelledError, GeneratorExit):
                    attempt_status = "cancelled"
                    raise
                finally:
                    # 在备用决策前结束本次计时，失败、取消和工具轮无正文均可独立定位。
                    record_timing(
                        "model_attempt", prepared.execution_id, attempt_started,
                        status=attempt_status, model=call.resolved.model.reference,
                        turn=turn, first_text_ms=first_text_ms,
                    )
            except AiError as error:
                # QQ 已有正文遇到模型超时直接结束；备用接管会清空这轮可投递内容。
                if error.code == "AI_TIMEOUT" and prepared.authority.entry == "qq" and text.strip():
                    raise
                if error.code == "AGENT_MODEL_RESPONSE_INVALID" and contains_tool_call_markup(text):
                    if not markup_retry:
                        # 仅重问产生异常的模型轮，不重放工具，也不消耗工具调用额度。
                        # 下一次 model_start 清除异常草稿，工具定义和已完成结果原样保留。
                        markup_retry = True
                        feedback = TurnMessage(role="user", text=(
                            "[系统提示] 上一条回复把工具调用标签写进了正文，已被拦截，"
                            "其中的调用没有执行。此前真实工具的执行结果仍然有效，勿重复执行。"
                            "请继续完成用户原始任务，不要只输出进度或声称未执行的操作已成功。"
                            + (
                                "本轮只允许给出最终正文，须根据已有结果说明任务完成情况，"
                                "不得再请求工具。"
                                if final_only else
                                "本轮工具权限和剩余额度保持不变，需要工具时请使用原生工具调用协议。"
                            )
                            + "回复正文不得包含 DSML、invoke、parameter 等控制标签。"
                        ))
                        size += len(bounded_json(feedback.model_dump(), maximum=None, depth=32))
                        if size > prepared.maximum_context_chars:
                            raise AgentError("AGENT_CONTEXT_TOO_LARGE", status_code=422) from error
                        base = [*base, feedback]
                        call = call.model_copy(update={"messages": (*call.messages, feedback)})
                        await emit(
                            "warning", turn, code="AGENT_MODEL_MARKUP_RETRIED",
                            message="正文混入工具调用标记，已要求模型重试",
                        )
                        continue
                if router is None:
                    raise
                if (
                    not markup_retry and not material_retry
                    and router.retry_invalid_response(error)
                ):
                    # 不重启执行图或追加失败草稿；同模型重问仍保留其已有私有延续。
                    # 伪调用和素材占位符已各有专用纠错，不能再叠加通用格式重试。
                    await emit(
                        "warning", turn, code="AGENT_MODEL_RESPONSE_RETRIED",
                        message="备用模型响应格式无效，保留当前上下文重试一次",
                    )
                    continue
                message = router.forward(error)
                # 仅在跨模型接管时清理旧延续；备用后续轮次需要自己的私有状态。
                base = [m.model_copy(update={"continuation": ()}) for m in base]
                call = call.model_copy(update={
                    "messages": tuple(
                        m.model_copy(update={"continuation": ()}) for m in call.messages
                    ),
                })
                await emit("warning", turn, code="AGENT_MODEL_FORWARDED", message=message)
                continue
            break
        # 按轮归档正文与思考；无工具的最终轮也要保存正文，避免轨迹缺少输出节点。
        trace: dict[str, object] = {}
        if completed.thinking.strip():
            trace["thinking"] = completed.thinking
        if completed.content.strip():
            trace["content"] = completed.content
        if completed.llm_response is not None:
            trace["llm_response"] = completed.llm_response
        if trace:
            await emit("model_end", turn, result=trace)
        previous = state.get("usage")
        usage = (
            completed.usage
            if previous is None
            else previous.add(completed.usage)
        )
        if final_only and completed.calls:
            raise AgentError("AGENT_TOOL_LIMIT", status_code=422)
        if not completed.calls:
            if not completed.content.strip():
                raise AgentError("AGENT_MODEL_RESPONSE_INVALID")
            await finish(turn, completed.model, usage)
        return {"messages": base, "turn": turn, "completed": completed, "usage": usage}

    async def finalize(state: AgentState) -> AgentState:
        """收尾轮只根据已有结果回答，模型无法再获得工具定义。"""
        return await model_node(state, final_only=True)

    def validate_batch(state: AgentState) -> AgentState:
        """整批检查 ID 和权限；参数错误保留为反馈，次数由执行节点按配置控制。"""
        calls = state["completed"].calls
        seen = set(state.get("seen", set()))
        for call in calls:
            if call.call_id in seen:
                raise AgentError("AGENT_TOOL_UNAUTHORIZED", status_code=403)
            seen.add(call.call_id)
        rejections = tools.validate_batch(calls)
        return {"seen": seen, "rejections": rejections}

    async def tools_node(state: AgentState) -> AgentState:
        """相邻独立查询有界并发，副作用形成屏障；模型上下文保持原调用顺序。"""
        completed, turn = state["completed"], state["turn"]
        messages = [
            *state["messages"],
            TurnMessage(
                role="assistant",
                text=completed.content,
                tool_calls=completed.calls,
                continuation=completed.continuation,
            ),
        ]
        total = state.get("total", 0)
        async def invoke(call: ToolCall, exhausted: bool) -> ToolResult:
            """单项失败作为真实错误回执交回模型，取消、额度与总期限保持原边界。"""
            remaining_timeout(prepared.request.timeout_seconds)
            started = time.monotonic()
            result = state["rejections"].get(call.call_id)
            rejected = result is not None
            if exhausted:
                # 超预算项必须补齐协议结果，但不能执行副作用或占用新的调用额度。
                result = ToolResult(
                    call_id=call.call_id, name=call.name, is_error=True,
                    content='{"code":"AGENT_TOOL_LIMIT","message":"工具调用次数已达配置上限"}',
                )
                code, message = "AGENT_TOOL_LIMIT", "工具调用次数已达配置上限"
                details = {"executed": False}
            elif rejected:
                error = json.loads(result.content)["error"]
                code, message = error["code"], error["message"]
                details = {"phase": "validation", "executed": False,
                           "validation_errors": error["issues"]}
            else:
                await emit(
                    "tool_start", turn, tool=call.name, call_id=call.call_id,
                    arguments=call.arguments,
                )
                # 记录与流消费者背压也计入原请求期限，过期后不再发起工具。
                remaining_timeout(prepared.request.timeout_seconds)
                try:
                    result = await tools.call(call)
                except Exception as error:
                    # 只转换当前工具的失败，不吞取消，不重放工具，也不取消同批其他调用。
                    code = error.code if isinstance(error, AiError) else (
                        "AGENT_TOOL_TIMEOUT" if isinstance(error, TimeoutError)
                        else "AGENT_TOOL_FAILED"
                    )
                    message = "工具调用失败，不能确认操作已完成；请根据已有结果继续处理。"
                    result = ToolResult(
                        call_id=call.call_id, name=call.name, is_error=True,
                        content=json.dumps({"error": {
                            "code": code, "type": type(error).__name__, "message": message,
                        }}, ensure_ascii=False),
                    )
                    details = {
                        "error_code": code,
                        "outcome": "result_rejected"
                        if isinstance(error, ToolResultRejectedError) else "unknown",
                    }
                else:
                    code = "AGENT_TOOL_FAILED" if result.is_error else None
                    message = "工具执行失败" if result.is_error else "工具执行完成"
                    details = {}
            await emit(
                "tool_result",
                turn,
                tool=call.name,
                call_id=call.call_id,
                code=code,
                message=message,
                duration_ms=(
                    0 if rejected or exhausted else int((time.monotonic() - started) * 1000)
                ),
                arguments=call.arguments,
                result={
                    **result.model_dump(),
                    **details,
                    "attachments": [
                        attachment.model_dump(mode="json") for attachment in result.attachments
                    ],
                },
            )
            if prepared.authority.entry == "admin":
                for attachment in result.attachments:
                    await emit("artifact", turn, attachment=attachment)
            return result

        batches: list[list[ToolCall]] = []
        for call in completed.calls:
            if (call.name in parallel_names and batches
                    and batches[-1][0].name in parallel_names
                    and len(batches[-1]) < MAX_PARALLEL_TOOL_CALLS):
                batches[-1].append(call)
            else:
                batches.append([call])
        for batch in batches:
            allocated = []
            for call in batch:
                exhausted = prepared.max_steps is not None and total >= prepared.max_steps
                allocated.append((call, exhausted))
                # 先按模型顺序预留额度；参数错误也占预算，超额项仅补协议结果。
                if not exhausted:
                    total += 1
            if len(batch) == 1:
                results = [await invoke(*allocated[0])]
            else:
                tasks = [asyncio.create_task(invoke(call, exhausted))
                         for call, exhausted in allocated]
                try:
                    results = await asyncio.gather(*tasks)
                finally:
                    # 超时、硬失败或关闭流均先取消并等待本批任务，再归还 MCP 和输入资源。
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                messages.append(TurnMessage(role="tool", tool_result=result))
            if len(batch) == 1 and image_queued(batch[0], results[0]):
                # 开画文案已经由网关发送；终止同批剩余调用及后续模型，不能等待或重复提交。
                if not completed.content.strip():
                    await emit("text_delta", turn, delta="图片任务已提交，完成后会自动发送。")
                await finish(turn, completed.model, state["usage"])
                return {"messages": messages, "total": total, "image_queued": True}
        return {"messages": messages, "total": total}

    def after_model(state: AgentState) -> str:
        """模型没有工具请求时结束，否则进入统一预检。"""
        return "validate_batch" if state["completed"].calls else END

    def after_tools(state: AgentState) -> str:
        """后台图片入队后结束，否则仅在配置的实际调用预算耗尽时收尾。"""
        if state.get("image_queued"):
            return END
        return (
            "finalize"
            if prepared.max_steps is not None and state["total"] >= prepared.max_steps
            else "model"
        )

    graph = StateGraph(AgentState)
    graph.add_node("model", model_node)
    graph.add_node("validate_batch", validate_batch)
    graph.add_node("tools", tools_node)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "model" if definitions else "finalize")
    graph.add_conditional_edges("model", after_model)
    graph.add_edge("validate_batch", "tools")
    graph.add_conditional_edges("tools", after_tools)
    graph.add_edge("finalize", END)
    return graph.compile()
