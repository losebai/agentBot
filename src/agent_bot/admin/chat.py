"""管理文本测试直接使用本地 AI 服务，不执行机器人工具或投递 QQ。"""

from contextlib import aclosing

from agent_bot.admin.models import ChatRequest, ChatResponse
from agent_bot.agent.errors import AgentError
from agent_bot.ai.contracts import TextRequest
from agent_bot.models import ChatMessage, LlmRequestOptions


class ChatProbe:
    """在运行时租约中执行独立管理会话，不修改机器人对话状态。"""

    def __init__(self, runtime) -> None:
        """持有运行时访问边界，避免热更新后继续使用旧客户端。"""
        self.runtime = runtime

    async def complete(self, request: ChatRequest, request_id: str) -> ChatResponse:
        """先校验模型选择，再借用当前 AI 服务完成独立普通对话。"""
        async with self.runtime.lease():
            body = await self.text_request(request, request_id, self.build_messages(request))
            result = await self.runtime.ai_service.complete(body)
            return ChatResponse(
                content=result.content, request_id=request_id, metadata=result.metadata()
            )

    def build_messages(self, request: ChatRequest) -> list[ChatMessage]:
        """只注入非空的服务端系统提示，不接纳客户端历史中的系统指令。"""
        prompt = self.runtime.config.chat_system_prompt.strip()
        messages = [ChatMessage(role="system", content=prompt)] if prompt else []
        messages.extend(item for item in request.messages if item.role != "system")
        messages.append(ChatMessage(role="user", content=request.prompt))
        return messages

    async def text_request(self, request: ChatRequest, request_id: str, messages) -> TextRequest:
        """显式模型优先，未指定时读取已选角色的主模型，不保留旧的全局默认。"""
        config = self.runtime.config
        model = request.model
        if model is None:
            if not config.chat_python_agent_code:
                raise AgentError("AGENT_REQUIRED", status_code=422)
            model = await self.runtime.agent_service.catalog.model_reference(
                config.chat_python_agent_code,
            )
        options = LlmRequestOptions(
            **{
                name: getattr(config, f"chat_llm_{name}")
                for name in LlmRequestOptions.model_fields
            }
        )
        return TextRequest(
            model=model,
            session_id=f"admin_{request.session_id}",
            request_id=request_id,
            prompt=request.prompt,
            messages=messages,
            options=options,
            timeout_seconds=min(config.chat_timeout_seconds, 300),
        )

    async def stream(self, request: ChatRequest, request_id: str):
        """整个流式响应持有同一运行时，断开时关闭模型输出迭代器。"""
        async with self.runtime.lease():
            messages = self.build_messages(request)
            body = await self.text_request(request, request_id, messages)
            async with aclosing(
                self.runtime.ai_service.stream(body)
            ) as events:
                async for event in events:
                    yield event
