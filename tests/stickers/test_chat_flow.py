"""通过真实执行图确认可选表情检索失败不会中断聊天正文。"""

import json

from agent.test_graph import prepared
from agent_bot.agent.contracts import ModelEvent, ModelTurn, ToolCall
from agent_bot.agent.graph import build_agent_graph
from agent_bot.agent.tools.langchain import LangChainTools
from agent_bot.agent.tools.runtime import BoundTools
from agent_bot.services.tool_images import capture_tool_images
from stickers.test_tools import tool_session


async def test_empty_sticker_search_allows_chat_to_finish_without_image():
    """本地图库无匹配时当前模型继续正文，不伪造图片发送。"""
    session, _, _ = tool_session()
    session.tools.service_provider().search.return_value = {"matches": []}

    class Provider:
        """只替代付费聊天模型；执行图、工具校验和表情检索均使用真实实现。"""

        async def stream_turn(self, call):
            """首轮检索，收到明确错误后继续正文，不补发虚构图片。"""
            results = [m.tool_result for m in call.messages if m.role == "tool"]
            if not results:
                yield ModelEvent(kind="turn_end", turn=ModelTurn(model="offline", calls=(
                    ToolCall(call_id="search", name="sticker_search", arguments={
                        "context": "加班累瘫了，想表达无奈",
                    }),
                )))
                return
            assert len(results) == 1 and not results[0].is_error
            assert json.loads(results[0].content)["matches"] == []
            yield ModelEvent(kind="text_delta", delta="辛苦啦，先歇一会儿。")
            yield ModelEvent(kind="turn_end", turn=ModelTurn(
                model="offline", content="辛苦啦，先歇一会儿。",
            ))

    run = prepared(5)
    run.authority = session.authority
    graph = build_agent_graph(Provider(), run, LangChainTools(BoundTools(
        session.definitions, {d.name: session.call for d in session.definitions},
    )))
    with capture_tool_images() as captured:
        events = [event async for event in graph.astream({}, stream_mode="custom")]
    assert events[-1].kind == "done"
    assert [event.delta for event in events if event.kind == "text_delta"] == [
        "辛苦啦，先歇一会儿。",
    ]
    assert not captured.items
    results = [event for event in events if event.kind == "tool_result"]
    assert len(results) == 1 and results[0].code is None
