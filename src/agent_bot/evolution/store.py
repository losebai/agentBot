"""在所选业务库中原子保存反馈、有限状态与因果事件，不写运行配置。"""

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from agent_bot.agent.errors import AgentError
from agent_bot.ai.database import AiDatabase, query
from agent_bot.evolution.contracts import PersonProfile
from agent_bot.evolution.rules import MAX_MOOD_DELTA, TRAITS, extract_feedback, extract_preference
from agent_bot.memory.policy import utc_now

DEFAULT_MOOD = 80
PERSON_PROFILE_DIGEST_PREFIX = 'v2:'


def _profile(row: dict) -> dict:
    """统一两种数据库的 JSON 返回值。"""
    return {**row, 'traits': json.loads(row['traits'])}


class EvolutionStore(AiDatabase):
    """演化范围行锁串行化观察、暂停与重置；角色关联可空且不拥有审计生命周期。"""

    def __init__(self, database, *, connect, clock: Callable[[], datetime] | None = None,
                 mood_enabled: bool = True):
        """观察窗口以处理时钟为准。"""
        super().__init__(database, connect=connect)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.mood_enabled = mood_enabled

    def _agent(self, connection, agent_id: int, *, lock: bool = False) -> None:
        """显式关联必须指向真实 Agent；独立演化路径不调用此校验。"""
        row = query(connection, 'SELECT id FROM agent_bot_agent WHERE id=%s'
                    + (' FOR UPDATE' if lock else ''), (agent_id,), one=True)
        if row is None:
            raise AgentError('AGENT_CONFIG_NOT_FOUND', status_code=404)

    @staticmethod
    def _mood_at(row: dict | None, now: int) -> tuple[int, int]:
        """结算低分期间的整小时恢复，达到初始分后不再累计剩余时间。"""
        if row is None or row['score'] is None:
            return DEFAULT_MOOD, now
        score = row['score']
        if score >= DEFAULT_MOOD:
            return score, now
        started_at = row['recovery_started_at']
        hours = max(0, now - started_at) // 3600
        score = min(DEFAULT_MOOD, score + hours * 2)
        return score, now if score == DEFAULT_MOOD else started_at + hours * 3600

    def _recover_mood(self, connection, agent_id: int) -> int:
        """持有 Agent 行锁后读取最新分数，仅在恢复实际生效时同事务写回。"""
        row = query(connection, 'SELECT score,recovery_started_at FROM agent_bot_agent_mood '
                    'WHERE agent_id=%s FOR UPDATE', (agent_id,), one=True)
        mood, started_at = self._mood_at(row, int(self.clock().timestamp()))
        if row is not None and mood != row['score']:
            with connection.cursor() as cursor:
                cursor.execute('UPDATE agent_bot_agent_mood SET score=%s,recovery_started_at=%s '
                               'WHERE agent_id=%s',
                               (mood, started_at if mood < DEFAULT_MOOD else None, agent_id))
        return mood

    async def person_state(self, agent_id: int | None) -> dict:
        """读取档案并持久化指定 Agent 已到期的自然恢复。"""
        def read(connection):
            """通过真实 Agent 验证需要读取的心情。"""
            profile = query(connection, 'SELECT content,evidence_digest FROM '
                            'agent_bot_person_profile WHERE scope_key=%s', ('global',), one=True)
            mood = None
            if agent_id is not None:
                self._agent(connection, agent_id, lock=self.mood_enabled)
                if self.mood_enabled:
                    mood = self._recover_mood(connection, agent_id)
            people: list[PersonProfile] | None = []
            if profile is not None:
                if profile['evidence_digest'].startswith(PERSON_PROFILE_DIGEST_PREFIX):
                    people = json.loads(profile['content'])
                elif profile['content'] is not None:
                    # 旧纯文本缺少可靠的人物边界，明确标记等待重新整理。
                    people = None
            return {'profile': people, 'mood': mood}
        return await self.run(read, write=agent_id is not None and self.mood_enabled)

    async def agent_mood(self, agent_code: str | None) -> int:
        """自动发言取得已持久化的心情，不加载共享档案。"""
        if not agent_code:
            raise AgentError('AGENT_REQUIRED', status_code=422)

        def read(connection):
            """只有真实且启用的 Agent 在没有心情记录时使用初始分。"""
            row = query(connection, 'SELECT id,enabled FROM agent_bot_agent '
                        'WHERE code=%s FOR UPDATE', (agent_code,), one=True)
            if row is None:
                raise AgentError('AGENT_CONFIG_NOT_FOUND', status_code=404)
            if not row['enabled']:
                raise AgentError('AGENT_CONFIG_DISABLED', status_code=409)
            return self._recover_mood(connection, row['id'])

        return await self.run(read, write=True)

    async def profile_evidence(self) -> tuple[str | None, list[dict]]:
        """只取明确全局共享且当前有效的记忆，使用摘要识别证据变化。"""
        def read(connection):
            """限制模型输入的条数，失效或已删除的记忆不参加归纳。"""
            profile = query(connection, 'SELECT evidence_digest FROM agent_bot_person_profile '
                            'WHERE scope_key=%s', ('global',), one=True)
            now = utc_now()
            evidence = query(connection, 'SELECT id,revision,content FROM chat_tagged_memory '
                             "WHERE scope='global' AND status='active' AND is_deleted=0 "
                             'AND (valid_from IS NULL OR valid_from<=%s) '
                             'AND (valid_until IS NULL OR valid_until>%s) '
                             'ORDER BY update_time DESC,id DESC LIMIT 8', (now, now))
            return profile['evidence_digest'] if profile else None, evidence
        return await self.run(read)

    async def save_person_profile(self, people: list[PersonProfile], digest: str) -> None:
        """保存结构化档案快照；证据清空时保存空列表。"""
        content = json.dumps(people, ensure_ascii=False)

        def write(connection):
            """使用范围主键覆盖此前生成的快照。"""
            with connection.cursor() as cursor:
                cursor.execute('INSERT INTO agent_bot_person_profile '
                               '(scope_key,content,evidence_digest) VALUES (%s,%s,%s) '
                               'ON DUPLICATE KEY UPDATE content=VALUES(content),'
                               'evidence_digest=VALUES(evidence_digest)',
                               ('global', content, digest))
        await self.run(write, write=True)

    async def change_mood(self, agent_id: int, delta: int, *, source_key: str) -> None:
        """在 Agent 行锁内单独结算恢复，再限制互动变化与最终分数。"""
        def write(connection):
            """分数、未满一小时的计时起点和来源在同一事务提交。"""
            self._agent(connection, agent_id, lock=True)
            if query(connection, 'SELECT source_key FROM agent_bot_agent_mood_event '
                     'WHERE agent_id=%s AND source_key=%s', (agent_id, source_key), one=True):
                return
            row = query(connection, 'SELECT score,recovery_started_at FROM agent_bot_agent_mood '
                        'WHERE agent_id=%s FOR UPDATE', (agent_id,), one=True)
            score, started_at = self._mood_at(row, int(self.clock().timestamp()))
            change = max(-MAX_MOOD_DELTA, min(MAX_MOOD_DELTA, delta))
            score = max(0, min(100, score + change))
            with connection.cursor() as cursor:
                cursor.execute('INSERT INTO agent_bot_agent_mood '
                               '(agent_id,score,recovery_started_at) VALUES (%s,%s,%s) '
                               'ON DUPLICATE KEY UPDATE score=VALUES(score),'
                               'recovery_started_at=VALUES(recovery_started_at)',
                               (agent_id, score, started_at if score < DEFAULT_MOOD else None))
                cursor.execute('INSERT INTO agent_bot_agent_mood_event (agent_id,source_key) '
                               'VALUES (%s,%s)', (agent_id, source_key))
        await self.run(write, write=True)

    def _scope(self, connection, agent_id: int | None, *, write: bool = False) -> dict:
        """通用范围独立存在；角色范围仅在显式关联有效角色时按需建立。"""
        key = f'agent:{agent_id}' if agent_id is not None else 'global'
        if agent_id is not None:
            self._agent(connection, agent_id, lock=write)
        row = query(connection, 'SELECT * FROM agent_bot_evolution_scope WHERE scope_key=%s'
                    + (' FOR UPDATE' if write else ''), (key,), one=True)
        if row is None:
            row = {'scope_key': key, 'agent_id': agent_id, 'enabled': 1, 'revision': 0}
            if write:
                with connection.cursor() as cursor:
                    cursor.execute('INSERT INTO agent_bot_evolution_scope '
                                   '(scope_key,agent_id,enabled,revision) VALUES (%s,%s,1,0)',
                                   (key, agent_id))
        return row

    @staticmethod
    def _config(scope: dict) -> dict:
        """配置版本与画像版本独立，暂停不改写原角色或已有画像。"""
        return {'enabled': bool(scope['enabled']), 'revision': scope['revision']}

    async def configure(
        self, agent_id: int | None, *, expected_revision: int, enabled: bool,
    ) -> dict:
        """暂停与观察共用同一父锁，过期配置不覆盖新状态。"""
        def write(connection):
            """只有当前配置版本可以更新，首次保存也受版本约束。"""
            scope = self._scope(connection, agent_id, write=True)
            old = self._config(scope)
            if old['revision'] != expected_revision:
                raise AgentError('AGENT_CONFIG_CONFLICT', status_code=409)
            with connection.cursor() as cursor:
                cursor.execute('UPDATE agent_bot_evolution_scope SET enabled=%s,'
                               'revision=revision+1 WHERE scope_key=%s',
                               (enabled, scope['scope_key']))
            return {'enabled': enabled, 'revision': expected_revision + 1}
        return await self.run(write, write=True)

    async def profiles(
        self, agent_id: int | None, *, after: int = 0, page: int | None = None, limit: int = 10
    ) -> dict:
        """画像支持直接页码，匿名主体不会作为其他用户的提示输入。"""
        if not 1 <= limit <= 100 or (page is not None and (page < 1 or after)):
            raise AgentError('AGENT_INVALID_PAGE', status_code=422)
        def read(connection):
            """同时读取配置和当前页，不修改证据消费状态。"""
            scope = self._scope(connection, agent_id)
            total = query(connection, 'SELECT COUNT(*) AS total FROM agent_bot_evolution_state '
                          'WHERE scope_key=%s', (scope['scope_key'],), one=True)['total']
            rows = query(connection, 'SELECT p.*,s.agent_id FROM agent_bot_evolution_state p '
                         'JOIN agent_bot_evolution_scope s ON s.scope_key=p.scope_key '
                         'WHERE p.scope_key=%s AND p.id>%s ORDER BY p.id LIMIT %s'
                         + (' OFFSET %s' if page is not None else ''),
                         (scope['scope_key'], after, limit + 1,
                          *(((page - 1) * limit,) if page is not None else ())))
            return {'config': self._config(scope),
                    'items': [_profile(row) for row in rows[:limit]],
                    'next_cursor': rows[limit - 1]['id'] if len(rows) > limit else None,
                    'total': total}
        return await self.run(read)

    def _profile(self, connection, profile_id: int, *, lock: bool = False) -> dict:
        """画像可独立定位；锁定查询使用当前读，避免 MySQL RR 复用过时快照。"""
        row = query(connection, 'SELECT p.*,s.agent_id FROM agent_bot_evolution_state p '
                    'JOIN agent_bot_evolution_scope s ON s.scope_key=p.scope_key '
                    'WHERE p.id=%s' + (' FOR UPDATE' if lock else ''),
                    (profile_id,), one=True)
        if row is None:
            raise AgentError('AGENT_CONFIG_NOT_FOUND', status_code=404)
        return _profile(row)

    def _owned_profile(self, connection, agent_id: int | None, profile_id: int) -> dict:
        """旧角色接口保留归属校验，不能借别的角色读取或重置画像。"""
        scope = self._scope(connection, agent_id)
        profile = self._profile(connection, profile_id)
        if profile['scope_key'] != scope['scope_key']:
            raise AgentError('AGENT_CONFIG_NOT_FOUND', status_code=404)
        return profile

    async def history(self, agent_id: int | None, profile_id: int, *, before: int = 0,
                      page: int | None = None, limit: int = 10) -> dict:
        """倒序分页返回原始反馈及因果引用，避免截断后无法追溯早期变化。"""
        def read(connection):
            """先验证画像归属，事件不能跨 Agent 查询。"""
            profile = self._owned_profile(connection, agent_id, profile_id)
            return self._history(connection, profile, before, page=page, limit=limit)
        return await self.run(read)

    def _history(self, connection, profile: dict, before: int, *, page: int | None = None,
                 limit: int = 10) -> dict:
        """画像详情和全局记录详情共用有界历史分页。"""
        if not 1 <= limit <= 100 or (page is not None and (page < 1 or before)):
            raise AgentError('AGENT_INVALID_PAGE', status_code=422)
        total = query(connection, 'SELECT COUNT(*) AS total FROM agent_bot_evolution_record '
                      'WHERE profile_id=%s', (profile['id'],), one=True)['total']
        rows = query(connection, 'SELECT * FROM agent_bot_evolution_record '
                     'WHERE profile_id=%s' + (' AND id<%s' if before else '')
                     + ' ORDER BY id DESC LIMIT %s' + (' OFFSET %s' if page is not None else ''),
                     (profile['id'], *((before,) if before else ()), limit + 1,
                      *(((page - 1) * limit,) if page is not None else ())))
        return {'profile': profile, 'items': [
            {**row, 'evidence_ids': json.loads(row['evidence_ids'])} for row in rows[:limit]
        ], 'next_cursor': rows[limit - 1]['id'] if len(rows) > limit else None,
            'total': total}

    async def record_history(self, profile_id: int, *, before: int = 0,
                             page: int | None = None, limit: int = 10) -> dict:
        """认证管理端可从跨范围列表直接查看依据，不要求先选择关联角色。"""
        return await self.run(lambda c: self._history(
            c, self._profile(c, profile_id), before, page=page, limit=limit
        ))

    async def records(self, *, before: int = 0, kind: str | None = None,
                      agent_id: int | None = None, unbound: bool = False,
                      page: int | None = None, limit: int = 10) -> dict:
        """跨范围记录倒序分页；类型和可选角色筛选不扩大普通对话的个人权限。"""
        if not 1 <= limit <= 100 or (page is not None and (page < 1 or before)):
            raise AgentError('AGENT_INVALID_PAGE', status_code=422)
        conditions, args = [], []
        if kind is not None:
            conditions.append('r.kind=%s')
            args.append(kind)
        if agent_id is not None:
            conditions.append('s.agent_id=%s')
            args.append(agent_id)
        if unbound:
            conditions.append('s.agent_id IS NULL')
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''

        def read(connection):
            """单次联表获取记录及当前关联名称，不要求关联角色仍存在。"""
            total = query(connection, 'SELECT COUNT(*) AS total FROM agent_bot_evolution_record r '
                          'JOIN agent_bot_evolution_state p ON p.id=r.profile_id '
                          'JOIN agent_bot_evolution_scope s ON s.scope_key=p.scope_key' + where,
                          tuple(args), one=True)['total']
            page_conditions, page_args = [*conditions], [*args]
            if before:
                page_conditions.append('r.id<%s')
                page_args.append(before)
            page_where = ' WHERE ' + ' AND '.join(page_conditions) if page_conditions else ''
            rows = query(connection, 'SELECT r.*,p.subject_key,p.scope_key,s.agent_id,'
                         'a.name AS agent_name FROM agent_bot_evolution_record r '
                         'JOIN agent_bot_evolution_state p ON p.id=r.profile_id '
                         'JOIN agent_bot_evolution_scope s ON s.scope_key=p.scope_key '
                         'LEFT JOIN agent_bot_agent a ON a.id=s.agent_id' + page_where
                         + ' ORDER BY r.id DESC LIMIT %s'
                         + (' OFFSET %s' if page is not None else ''),
                         (*page_args, limit + 1,
                          *(((page - 1) * limit,) if page is not None else ())))
            return {'items': [{**row, 'evidence_ids': json.loads(row['evidence_ids'])}
                              for row in rows[:limit]],
                    'next_cursor': rows[limit - 1]['id'] if len(rows) > limit else None,
                    'total': total}
        return await self.run(read)

    def _event(self, connection, profile_id: int, source_key: str, kind: str,
               dimension: str, direction: int, excerpt: str, stamp: datetime,
               *, before=None, after=None, evidence=()) -> int:
        """记录值均来自真实入口或固定状态机，不接受模型构造的来源引用。"""
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO agent_bot_evolution_record '
                           '(profile_id,source_key,kind,dimension,direction,excerpt,observed_at,'
                           'consumed,before_value,after_value,evidence_ids) '
                           'VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s)',
                           (profile_id, source_key, kind, dimension, direction, excerpt, stamp,
                            before, after, json.dumps(evidence)))
            return cursor.lastrowid

    async def read_traits(self, agent_id: int | None, *, subject_key: str) -> dict[str, int]:
        """只读已提交习惯，不创建范围或画像；专属非零习惯优先，暂停范围不应用。"""
        def read(connection):
            """一次事务读取通用和角色范围，不锁定或消费任何反馈证据。"""
            traits = dict.fromkeys(TRAITS, 0)
            scopes = (None, agent_id) if agent_id is not None else (None,)
            for scope_id in scopes:
                scope = self._scope(connection, scope_id)
                if not scope['enabled']:
                    continue
                row = query(connection, 'SELECT traits FROM agent_bot_evolution_state '
                            'WHERE scope_key=%s AND subject_key=%s',
                            (scope['scope_key'], subject_key), one=True)
                if row is not None:
                    traits.update({key: value for key, value in json.loads(row['traits']).items()
                                   if scope_id is None or value})
            return traits
        return await self.run(read)

    async def enabled_learning_scopes(self, agent_id: int | None) -> tuple[int | None, ...]:
        """在同一次读取中找出允许发起后台学习的通用和角色范围。"""
        def read(connection):
            """复用各范围的暂停配置，不建立新记录。"""
            scopes = (None, agent_id) if agent_id is not None else (None,)
            return tuple(scope for scope in scopes if self._scope(connection, scope)['enabled'])
        return await self.run(read)

    async def observe(self, agent_id: int | None, *, subject_key: str, source_key: str,
                      text: str | None, observed_at: datetime,
                      preference=False, auto_advance=True) -> dict | None:
        """读取已有习惯，并仅以真实当前反馈推动状态；重复来源不增加支持。"""
        if observed_at.utcoffset() is None:
            raise ValueError('evolution source time requires timezone')
        stamp = observed_at.astimezone(timezone.utc).replace(tzinfo=None)
        feedback = ((extract_preference(text) if preference else extract_feedback(text))
                    if text else ())

        def write(connection):
            """锁定 Agent 后一次提交证据和状态，失败不会出现无依据的变化。"""
            scope = self._scope(connection, agent_id, write=True)
            if not scope['enabled']:
                return None
            row = query(connection, 'SELECT * FROM agent_bot_evolution_state '
                        'WHERE scope_key=%s AND subject_key=%s',
                        (scope['scope_key'], subject_key), one=True)
            if not feedback:
                return self._profile(connection, row['id']) if row else None
            if row is None:
                with connection.cursor() as cursor:
                    cursor.execute('INSERT INTO agent_bot_evolution_state '
                                   '(scope_key,subject_key,traits,revision) VALUES (%s,%s,%s,1)',
                                   (scope['scope_key'], subject_key,
                                    json.dumps(dict.fromkeys(TRAITS, 0))))
                    profile_id = cursor.lastrowid
                row = query(connection, 'SELECT * FROM agent_bot_evolution_state WHERE id=%s',
                            (profile_id,), one=True)
            profile = _profile(row)
            for dimension, direction in feedback:
                if preference:
                    # 已消费过同条记忆的相同方向，标签或证据版本变化不能再次强化。
                    prefix = source_key.rsplit(':', 1)[0] + ':%'
                    consumed = query(connection, 'SELECT id FROM agent_bot_evolution_record '
                        "WHERE profile_id=%s AND dimension=%s AND kind='feedback' "
                        'AND source_key LIKE %s AND direction=%s AND consumed=1',
                        (row['id'], dimension, prefix, direction), one=True)
                    if consumed:
                        continue
                existing = query(connection, 'SELECT id FROM agent_bot_evolution_record '
                                 "WHERE profile_id=%s AND source_key=%s AND kind='feedback' "
                                 'AND dimension=%s', (row['id'], source_key, dimension), one=True)
                if existing:
                    if auto_advance:
                        self._advance(connection, profile, dimension,
                                      self.clock().astimezone(timezone.utc).replace(tzinfo=None))
                    continue
                self._event(connection, row['id'], source_key, 'feedback', dimension,
                            direction, text.strip(), stamp)
                now = self.clock().astimezone(timezone.utc).replace(tzinfo=None)
                if auto_advance:
                    self._advance(connection, profile, dimension, now)
            return self._owned_profile(connection, agent_id, row['id'])
        return await self.run(write, write=True)

    @staticmethod
    def _valid_feedback(connection, rows) -> list[dict]:
        """记忆反馈每次重新核对当前版本和有效性，遗忘或修正后不再作为待应用依据。"""
        from agent_bot.memory.policy import effective_status

        valid, seen = [], set()
        for row in rows:
            original_source = row.get('source_key', '')
            if row.get('source_key', '').startswith('memory:'):
                _, memory_id, revision = row['source_key'].split(':')
                memory = query(connection, 'SELECT * FROM chat_tagged_memory WHERE id=%s',
                               (int(memory_id),), one=True)
                if (memory is None or memory['is_deleted'] or memory['kind'] != 'preference'
                        or memory['revision'] != int(revision)
                        or effective_status(memory) != 'active'):
                    continue
                source = query(connection, 'SELECT source_ref FROM chat_memory_evidence '
                    "WHERE memory_id=%s AND source_kind='self_report' ORDER BY id LIMIT 1",
                    (int(memory_id),), one=True)
                if source and source['source_ref']:
                    original_source = source['source_ref'].removeprefix('autonomy:')
            signature = (original_source, row.get('direction'))
            if signature not in seen:
                valid.append(row)
                seen.add(signature)
        return valid

    @staticmethod
    def _memory_evidence(memories) -> list[dict]:
        """有效偏好只贡献有来源的固定方向，按原事件去重并公开记忆版本供核对。"""
        result, seen = [], set()
        for memory in memories:
            for dimension, direction in extract_preference(memory.content):
                for source in memory.sources:
                    if source.source_kind != 'self_report':
                        continue
                    # 同条记忆每个版本仅展示一次；是否可再次推动由已消费反馈检查决定。
                    key = f'memory:{memory.id}:{memory.revision}'
                    if (key, dimension) in seen:
                        continue
                    seen.add((key, dimension))
                    result.append({'memory_id': memory.id, 'revision': memory.revision,
                                   'dimension': dimension, 'direction': direction,
                                   'source_key': key, 'excerpt': source.excerpt[:300],
                                   'content': memory.content})
        return result

    def _research(self, connection, profile: dict, memories=()) -> dict:
        """只读研究真实未消费反馈，预览摘要绑定证据、画像版本和当前规则。"""
        now = self.clock().astimezone(timezone.utc).replace(tzinfo=None)
        after = dict(profile['traits'])
        evidence, changes = [], []
        memory_evidence = self._memory_evidence(memories)
        valid_keys = {row['source_key'] for row in self._valid_feedback(connection,
                      [{'source_key': item['source_key']} for item in memory_evidence])}
        memory_evidence = [item for item in memory_evidence if item['source_key'] in valid_keys]
        saved_memories = query(connection,
            'SELECT source_key FROM agent_bot_evolution_record WHERE profile_id=%s '
            "AND kind='feedback' AND source_key LIKE 'memory:%%'", (profile['id'],))
        displayed = {(item['memory_id'], item['dimension']) for item in memory_evidence}
        for source in self._valid_feedback(connection, saved_memories):
            _, memory_id, _revision = source['source_key'].split(':')
            row = query(connection, 'SELECT content,revision FROM chat_tagged_memory WHERE id=%s',
                        (int(memory_id),), one=True)
            excerpt = query(connection, 'SELECT excerpt FROM chat_memory_evidence '
                "WHERE memory_id=%s AND source_kind='self_report' ORDER BY id LIMIT 1",
                (int(memory_id),), one=True)
            for dimension, direction in extract_preference(row['content']):
                if (int(memory_id), dimension) not in displayed:
                    memory_evidence.append({'memory_id': int(memory_id),
                        'revision': row['revision'], 'dimension': dimension,
                        'direction': direction, 'source_key': source['source_key'],
                        'excerpt': excerpt['excerpt'] if excerpt else '',
                        'content': row['content']})
                    displayed.add((int(memory_id), dimension))
        memory_evidence.sort(key=lambda item: (item['memory_id'], item['dimension']))
        for dimension in TRAITS:
            rows = query(connection,
                         'SELECT id,source_key,direction,observed_at '
                         'FROM agent_bot_evolution_record '
                         "WHERE profile_id=%s AND dimension=%s AND kind='feedback' AND consumed=0 "
                         'AND observed_at>=%s AND observed_at<=%s ORDER BY id',
                         (profile['id'], dimension, now - timedelta(days=90), now))
            rows = self._valid_feedback(connection, rows)
            evidence.extend(row['id'] for row in rows)
            net = sum(row['direction'] for row in rows)
            direction = 1 if net > 0 else -1
            dates = [datetime.fromisoformat(str(row['observed_at']))
                     for row in rows if row['direction'] == direction]
            eligible = abs(net) >= 1
            if eligible:
                after[dimension] = max(-3, min(3, after[dimension] + direction))
            changes.append({'dimension': dimension, 'before': profile['traits'][dimension],
                            'after': after[dimension], 'net_support': net,
                            'dates': len({date.date() for date in dates}), 'eligible': eligible,
                            'evidence_ids': [row['id'] for row in rows],
                            'memory_evidence': [item for item in memory_evidence
                                                if item['dimension'] == dimension]})
        payload = {'profile_id': profile['id'], 'revision': profile['revision'],
                   'before': profile['traits'], 'after': after, 'changes': changes,
                   'evidence_ids': evidence, 'memory_evidence': memory_evidence,
                   'rule_version': 2}
        digest = json.dumps(payload, sort_keys=True).encode()
        payload['preview_key'] = hashlib.sha256(digest).hexdigest()
        return payload

    async def preview(self, profile_id: int, *, memories=()) -> dict:
        """管理员只读预览，不生成证据、不消费反馈、不调用付费模型。"""
        return await self.run(
            lambda db: self._research(db, self._profile(db, profile_id), memories))

    async def advance_profile(self, profile_id: int, *, expected_revision: int,
                              preview_key: str, memories=()) -> dict:
        """手动演进仅消费已预览且成熟的真实证据，暂停或新反馈使旧预览失效。"""
        def write(connection):
            """锁定范围后重新研究，避免预览期间到达的反向反馈被遗漏。"""
            old = self._profile(connection, profile_id)
            scope = query(connection, 'SELECT * FROM agent_bot_evolution_scope '
                          'WHERE scope_key=%s FOR UPDATE', (old['scope_key'],), one=True)
            profile = self._profile(connection, profile_id, lock=True)
            research = self._research(connection, profile, memories)
            if (not scope['enabled'] or profile['revision'] != expected_revision
                    or research['preview_key'] != preview_key):
                raise AgentError('AGENT_CONFIG_CONFLICT', status_code=409)
            now = self.clock().astimezone(timezone.utc).replace(tzinfo=None)
            for dimension in TRAITS:
                self._advance(connection, profile, dimension, now, manual=True)
            return self._profile(connection, profile_id)
        return await self.run(write, write=True)

    async def advance_automatically(self, profile_id: int) -> dict | None:
        """后台收集完一批证据后统一应用，范围锁避免多 worker 重复消费或遗漏反向证据。"""
        def write(connection):
            """自动变化沿用范围暂停与三次净支持，每个维度一轮最多变化一档。"""
            old = self._profile(connection, profile_id)
            scope = query(connection, 'SELECT * FROM agent_bot_evolution_scope '
                          'WHERE scope_key=%s FOR UPDATE', (old['scope_key'],), one=True)
            if not scope['enabled']:
                return None
            profile = self._profile(connection, profile_id, lock=True)
            now = self.clock().astimezone(timezone.utc).replace(tzinfo=None)
            for dimension in TRAITS:
                self._advance(connection, profile, dimension, now)
            return self._profile(connection, profile_id)
        return await self.run(write, write=True)

    def _advance(self, connection, profile: dict, dimension: str, stamp: datetime,
                 *, manual=False) -> None:
        """自动净支持三次、手动一次；不要求跨日等待，消费后最多变化一档。"""
        rows = query(connection, 'SELECT id,source_key,direction,observed_at,excerpt '
                         'FROM agent_bot_evolution_record '
                     "WHERE profile_id=%s AND dimension=%s AND kind='feedback' AND consumed=0 "
                     'AND observed_at>=%s AND observed_at<=%s ORDER BY id',
                     (profile['id'], dimension, stamp - timedelta(days=90), stamp))
        rows = self._valid_feedback(connection, rows)
        net = sum(row['direction'] for row in rows)
        direction = 1 if net > 0 else -1
        if abs(net) < (1 if manual else 3):
            return
        before = profile['traits'][dimension]
        after = max(-3, min(3, before + direction))
        # 无论是否达到边界均消费成熟证据，避免未来反向变化时旧反馈重新强化。
        with connection.cursor() as cursor:
            cursor.execute('UPDATE agent_bot_evolution_record SET consumed=1 '
                           "WHERE profile_id=%s AND dimension=%s AND kind='feedback' "
                           'AND consumed=0 AND observed_at<=%s',
                           (profile['id'], dimension, stamp))
        if before == after:
            return
        profile['traits'][dimension] = after
        self._event(connection, profile['id'], uuid.uuid4().hex, 'change', dimension,
                    direction, ('手动确认真实反馈及有效偏好记忆，净支持达到一次。' if manual
                                else '独立反馈净支持达到三次，不要求跨日期等待。'),
                    stamp, before=before, after=after, evidence=[row['id'] for row in rows])
        with connection.cursor() as cursor:
            cursor.execute('UPDATE agent_bot_evolution_state SET traits=%s,'
                           'revision=revision+1 WHERE id=%s',
                           (json.dumps(profile['traits']), profile['id']))

    async def reset(self, agent_id: int | None, profile_id: int, *, expected_revision: int) -> dict:
        """重置保留审计记录并消费所有旧反馈，旧请求重放也不能复活证据。"""
        def write(connection):
            """父锁覆盖版本检查、证据消费与画像清零。"""
            self._scope(connection, agent_id, write=True)
            old = self._owned_profile(connection, agent_id, profile_id)
            return self._reset(connection, old, expected_revision)
        return await self.run(write, write=True)

    async def reset_profile(self, profile_id: int, *, expected_revision: int) -> dict:
        """独立管理以画像定位并锁定所属范围，角色解除关联后仍可重置。"""
        def write(connection):
            """先定位范围，再加锁后重读版本，不能用锁前快照覆盖并发演化。"""
            old = self._profile(connection, profile_id)
            query(connection, 'SELECT scope_key FROM agent_bot_evolution_scope '
                  'WHERE scope_key=%s FOR UPDATE', (old['scope_key'],), one=True)
            return self._reset(connection, self._profile(connection, profile_id, lock=True),
                               expected_revision)
        return await self.run(write, write=True)

    def _reset(self, connection, old: dict, expected_revision: int) -> dict:
        """调用方已锁定范围，清零与消费旧证据在同一事务提交。"""
        if old['revision'] != expected_revision:
            raise AgentError('AGENT_CONFIG_CONFLICT', status_code=409)
        profile_id = old['id']
        with connection.cursor() as cursor:
            cursor.execute('UPDATE agent_bot_evolution_state SET traits=%s,'
                           'revision=revision+1 WHERE id=%s',
                           (json.dumps(dict.fromkeys(TRAITS, 0)), profile_id))
            cursor.execute('UPDATE agent_bot_evolution_record SET consumed=1 '
                           'WHERE profile_id=%s', (profile_id,))
        self._event(connection, profile_id, uuid.uuid4().hex, 'reset', '', 0,
                    '管理员重置表达习惯；此前反馈不再参与演化。',
                    self.clock().astimezone(timezone.utc).replace(tzinfo=None))
        return self._profile(connection, profile_id)
