"""在异步收发链路中复用统一会话仓库，只恢复已有确认回执，不重试平台副作用。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING

from agent_bot.database_pool import finish_database_write
from agent_bot.services.chat_timing import chat_stage
from agent_bot.services.tool_operations import DeliveryEffect, ToolOperationStore
from agent_bot.state import ConversationContext, MemoryCompression

if TYPE_CHECKING:
    from agent_bot.session_context import ContextDelivery, SessionContextStore


class SessionDeliveryStore:
    """将当前运行时的同步会话仓库适配为异步接口，不读取旧出站正文表。"""

    def __init__(
        self,
        store_provider: Callable[[], SessionContextStore],
        *,
        receipts_provider: Callable[[], ToolOperationStore] | None = None,
        live_receipts_provider: Callable[[], dict[str, DeliveryEffect]] | None = None,
        memory_store_provider: Callable[[], object | None] | None = None,
    ) -> None:
        """每次操作固定一个运行时仓库，已开始的写事务即使取消也等待完成。"""
        self._store_provider = store_provider
        self._receipts_provider = receipts_provider
        self._live_receipts_provider = live_receipts_provider
        self._memory_store_provider = memory_store_provider

    async def context(
        self,
        session_id: str,
        *,
        exclude_request_id: str | None = None,
    ) -> ConversationContext:
        """异步读取并补记真实发送；未发生补记时直接复用首个历史快照。"""
        with chat_stage("chat_context"):
            return await self._context(session_id, exclude_request_id=exclude_request_id)

    async def _context(
        self, session_id: str, *, exclude_request_id: str | None,
    ) -> ConversationContext:
        """同步数据库回调均在线程执行，只在对账改变消息流时重新读取。"""
        store = self._store_provider()
        context = await finish_database_write(
            partial(
                store.context,
                session_id,
                exclude_request_id=exclude_request_id,
            )
        )
        if context.generation_id is None:
            return context
        if not await self._reconcile(store, session_id, context.generation_id):
            return context
        return await finish_database_write(
            partial(
                store.context,
                session_id,
                exclude_request_id=exclude_request_id,
            )
        )

    async def compact(
        self, session_id: str, *, history_max_chars: int | None = None,
    ) -> MemoryCompression | None:
        """在发送前把 Agent 有效历史水位批量落盘，避免每轮只裁模型副本。"""
        store = self._store_provider()
        compact = getattr(store, "compact", None)
        if compact is None:
            return None
        return await finish_database_write(
            lambda: compact(session_id, history_max_chars=history_max_chars),
        )

    async def record_received(
        self,
        session_id: str,
        content: str,
        *,
        request_id: str,
        created_at: datetime | None = None,
        generation_id: str | None = None,
        source: dict[str, str] | None = None,
        no_reply_reason: str | None = None,
    ) -> MemoryCompression | None:
        """原样传递事件身份，已知沉默的群消息在一个异步事务中登记并结束。"""
        store = self._store_provider()
        source_options = {"source": source} if source is not None else {}
        if no_reply_reason is not None:
            source_options["no_reply_reason"] = no_reply_reason
        return await finish_database_write(
            lambda: store.record_received(
                session_id,
                content,
                request_id=request_id,
                created_at=created_at,
                generation_id=generation_id,
                **source_options,
            )
        )

    async def finish_received(
        self,
        session_id: str,
        request_id: str,
        *, no_reply_reason: str | None = None,
    ) -> MemoryCompression | None:
        """结束在途保护，可附宿主未回复状态，不能登记为平台发送回执。"""
        store = self._store_provider()
        return await finish_database_write(partial(
            store.finish_request, session_id, request_id, no_reply_reason=no_reply_reason,
        ))

    async def record_failure(
        self, session_id: str, request_id: str, prompt: str, *, error_code: str,
        error_type: str, completed_tool_calls: int, request_context: dict,
    ) -> MemoryCompression | None:
        """失败先持久归档，再标记原用户事件；失败说明不能覆盖原调用或冒充成功。"""
        from agent_bot.ai.call_records import CallRecordStore

        store = self._store_provider()
        await CallRecordStore(store.params, connect=store.connect).record_failure(
            session_id, request_id, prompt, error_code=error_code, error_type=error_type,
            completed_tool_calls=completed_tool_calls, request_context=request_context,
        )
        return await finish_database_write(partial(
            store.finish_request, session_id, request_id,
            failure_reason=f"错误类型={error_type}；错误代码={error_code}",
        ))

    async def claim_delivery(
        self,
        session_id: str,
        generation_id: str,
        delivery_id: str,
        request_id: str | None,
        message_id: str | None,
        content: str,
        material_ids: tuple[str, ...],
        *,
        allow_empty_content: bool = False,
    ) -> ContextDelivery | None:
        """发送前持久占位；仅表情回执可登记空正文，未知结果仍禁止自动重发。"""
        store = self._store_provider()
        return await finish_database_write(
            lambda: store.claim_delivery(
                session_id=session_id,
                generation_id=generation_id,
                delivery_id=delivery_id,
                request_id=request_id,
                message_id=message_id,
                content=content,
                material_ids=material_ids,
                allow_empty_content=allow_empty_content,
            )
        )

    async def finish_delivery(
        self,
        delivery_id: str,
        message_id: str | None,
        *,
        session_id: str,
    ) -> ContextDelivery:
        """平台成功且回执已保存后，按明确 session 完成原投递占位。"""
        store = self._store_provider()
        delivery = await finish_database_write(
            lambda: store.finish_delivery(session_id, delivery_id, message_id),
        )
        if self._memory_store_provider is not None:
            memory = self._memory_store_provider()
            if memory is not None:
                # 平台确认与上下文成功后才计采用；重试依靠请求/事实版本回执去重。
                await finish_database_write(
                    lambda: memory.record_adoption(
                        session_id, delivery.request_id, delivery.content
                    ),
                )
        return delivery

    async def record(
        self,
        session_id: str,
        generation_id: str,
        delivery_id: str,
        request_id: str | None,
        message_id: str | None,
        content: str,
        material_ids: tuple[str, ...],
    ) -> bool:
        """导入明确已发送的消息；代际和幂等校验均交给统一仓库。"""
        store = self._store_provider()
        return await finish_database_write(
            lambda: store.record(
                session_id=session_id,
                generation_id=generation_id,
                delivery_id=delivery_id,
                request_id=request_id,
                message_id=message_id,
                content=content,
                material_ids=material_ids,
            )
        )

    async def list_messages(
        self,
        session_id: str,
        generation_id: str,
        limit: int = 100,
    ) -> tuple[ContextDelivery, ...]:
        """只列出指定代际的成功消息，补记已确认回执但不触发任何平台调用。"""
        store = self._store_provider()
        await self._reconcile(store, session_id, generation_id)
        return await finish_database_write(
            partial(
                store.list_messages,
                session_id,
                generation_id,
                limit,
            )
        )

    async def _reconcile(
        self,
        store: SessionContextStore,
        session_id: str,
        generation_id: str,
    ) -> bool:
        """只核对未确认身份；返回是否补记成功，未知结果不触发发送或历史重读。"""
        if self._receipts_provider is None and self._live_receipts_provider is None:
            return False
        identities = await finish_database_write(
            partial(
                store.pending_deliveries,
                session_id,
                generation_id,
            )
        )
        receipts = self._receipts_provider() if self._receipts_provider else None
        live = self._live_receipts_provider() if self._live_receipts_provider else {}
        changed = False
        for delivery_id in identities:
            effect = live.get(delivery_id)
            if effect is None and receipts is not None:
                effect = await receipts.completed(delivery_id, "outgoing_message")
            if isinstance(effect, DeliveryEffect):
                await finish_database_write(
                    partial(
                        store.finish_delivery,
                        session_id,
                        delivery_id,
                        effect.message_id,
                    )
                )
                live.pop(delivery_id, None)
                changed = True
        return changed
