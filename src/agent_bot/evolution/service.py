"""回复只读已有习惯，后台按服务器绑定的真人来源判断并学习，不阻塞正文生成。"""

import asyncio
import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from agent_bot.agent.contracts import AgentRequest, ExecutionAuthority
from agent_bot.ai.automatic_decision import AutomaticDecisionService
from agent_bot.database_pool import finish_database_write
from agent_bot.evolution.rules import evolution_prompt
from agent_bot.evolution.store import EvolutionStore
from agent_bot.services.request_deadline import clear_request_deadline
from agent_bot.services.tagged_memory import MemoryIdentity
from agent_bot.state import current_conversation_source

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, repr=False)
class _Observation:
    """入队时固定可信身份、原文和时间，后台不再读取其他请求的上下文。"""

    agent_id: int | None
    subject: str
    source: str
    text: str
    stamp: datetime
    session_id: str
    memory_identity: MemoryIdentity | None


class EvolutionService:
    """持有串行学习队列及专属决策客户端，习惯读取不等待模型或新增证据。"""

    def __init__(self, store: EvolutionStore, *, secret: str, memories=None,
                 automatic_decision: AutomaticDecisionService | None = None):
        """专属决策客户端随本实例释放；会话密钥隔离匿名主体命名空间。"""
        self.store = store
        self.memories = memories
        self.automatic_decision = automatic_decision
        self._secret = secret.encode()
        self._queue: asyncio.Queue[_Observation] = asyncio.Queue()
        self._pending: set[tuple[int | None, str]] = set()
        self._worker: asyncio.Task[None] | None = None
        self._closed = False

    def _key(self, *parts: str) -> str:
        """不同用途独立加域，防止消息引用与主体摘要互相复用。"""
        return hmac.new(self._secret, json.dumps(('evolution', *parts)).encode(),
                        hashlib.sha256).hexdigest()

    async def suggestions(
        self, agent_id: int | None, request: AgentRequest, authority: ExecutionAuthority,
    ) -> str:
        """只有真人来源可读取对应习惯；新反馈入队，本轮不等待或应用其学习结果。"""
        memory_identity = None
        if authority.entry == 'admin':
            subject = self._key('admin')
            source = self._key('admin-source', request.session_id, request.request_id)
            text, stamp = request.prompt, datetime.now(timezone.utc)
        else:
            binding = current_conversation_source.get()
            if binding is None or binding.session_id != request.session_id:
                return ''
            facts = binding.source
            if (facts.get('source_kind') != 'user' or facts.get('platform') != 'qq'
                    or not facts.get('speaker_id') or not facts.get('source_event_id')
                    or not facts.get('bot_id') or facts.get('source_text') is None):
                return ''
            subject = self._key('qq', facts['bot_id'], facts['speaker_id'])
            source = self._key('qq-source', facts['bot_id'], facts['source_event_id'])
            text, stamp = facts['source_text'], binding.created_at
            # 画像主体仍用匿名键；标签记忆需要用真实用户生成同一作用域。
            if binding.user_id is not None and 'memory' in authority.allowed_tools:
                memory_identity = MemoryIdentity(bot_id=facts['bot_id'],
                    user_id=binding.user_id, session_id=request.session_id)
        traits = await self.store.read_traits(agent_id, subject_key=subject)
        observation = _Observation(agent_id, subject, source, text, stamp,
                                   request.session_id, memory_identity)
        self._enqueue(observation)
        return evolution_prompt(traits)

    def _enqueue(self, observation: _Observation) -> None:
        """同一在途来源只排队一次；清除回复期限，后台按自己的模型超时执行。"""
        if self._closed:
            raise RuntimeError('evolution service is closed')
        key = (observation.agent_id, observation.source)
        if key in self._pending:
            return
        self._pending.add(key)
        self._queue.put_nowait(observation)
        if self._worker is None:
            with clear_request_deadline():
                self._worker = asyncio.create_task(self._run(), name='personality-learning')

    async def _run(self) -> None:
        """逐条判断，失败只记录安全错误码，不重试或把异常传播给已结束的回复。"""
        try:
            while not self._queue.empty():
                observation = self._queue.get_nowait()
                try:
                    await self._learn(observation)
                except Exception as error:
                    logger.warning('人格学习后台失败：error=%s code=%s', type(error).__name__,
                                   getattr(error, 'code', 'EVOLUTION_LEARNING_FAILED'))
                finally:
                    self._pending.discard((observation.agent_id, observation.source))
                    self._queue.task_done()
        finally:
            self._worker = None

    async def _learn(self, observation: _Observation) -> None:
        """许可后才保存真人反馈与偏好；暂停和来源去重继续由存储事务复核。"""
        if self.automatic_decision is not None and not await self.automatic_decision.allows(
            'evolve_personality', context=observation.text, session_id=observation.session_id,
        ):
            return
        scopes = (None, observation.agent_id) if observation.agent_id is not None else (None,)
        if observation.memory_identity is not None and self.memories is not None:
            preferences = await finish_database_write(
                lambda: self.memories.evolution_preferences(observation.memory_identity))
            for scope in scopes:
                for memory in preferences:
                    evidence = next((
                        source for source in memory.sources if source.source_kind == 'self_report'
                        and source.source_ref and source.source_time is not None
                    ), None)
                    if evidence is not None:
                        await self.store.observe(scope, subject_key=observation.subject,
                            source_key=f'memory:{memory.id}:{memory.revision}',
                            text=memory.content, observed_at=evidence.source_time, preference=True)
        for scope in scopes:
            await self.store.observe(scope, subject_key=observation.subject,
                source_key=observation.source, text=observation.text, observed_at=observation.stamp)

    async def wait_until_idle(self) -> None:
        """显式等待已排队学习，用于验收和独立调用方；回复链路不得等待此方法。"""
        await self._queue.join()

    async def aclose(self) -> None:
        """热刷新或停机先取消并等待学习，再释放专属模型，避免访问已关闭的连接池。"""
        if self._closed:
            return
        self._closed = True
        try:
            if self._worker is not None:
                self._worker.cancel()
                try:
                    await self._worker
                except asyncio.CancelledError:
                    pass
        finally:
            while not self._queue.empty():
                observation = self._queue.get_nowait()
                self._pending.discard((observation.agent_id, observation.source))
                self._queue.task_done()
            if self.automatic_decision is not None:
                await self.automatic_decision.service.aclose()
