"""以数据库事务仲裁任务幂等、配额、执行权和投递确认。"""

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from agent_bot.ai.database import AiDatabase, query
from agent_bot.ai.errors import AiError
from agent_bot.jobs.contracts import JOB_ID, QQ_ID, JobRecord, JobView

LEASE_SECONDS = 360
MAX_ATTEMPTS = 3


class JobStore(AiDatabase):
    """所有写入均沿用等待线程完成的事务边界，不自动执行 DDL。"""

    def __init__(self, database, *, connect, clock=None):
        """可注入时间源，生产统一使用 UTC。"""
        super().__init__(database, connect=connect)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def now(self):
        """SQL 使用无时区 UTC DATETIME，比较不依赖机器本地时区。"""
        return self.clock().astimezone(timezone.utc).replace(tzinfo=None)

    def _view(self, row, *, internal=False, summary=False):
        """按明确白名单构造对外视图，内部字段不进入工具结果。"""
        model = JobRecord if internal else JobView
        values = {key: row[key] for key in model.model_fields
                  if key not in {'autonomy_profile_id', 'mention_target_id'}}
        context = row.get('execution_context')
        if isinstance(context, str):
            context = json.loads(context)
        delivery = context.get('delivery') if context is not None else None
        # 已校验的目标随快照及周期续排持久保存，不能用创建者覆盖他人提醒。
        values['mention_target_id'] = (
            delivery['mention_target_id'] if delivery is not None else row['sender_id']
        ) if row['scene'] == 'group' else None
        if internal:
            values['execution_context'] = context
        reference = row.get('model', '')
        if reference.startswith('autonomy:'):
            values['autonomy_profile_id'] = reference.split(':')[1]
        if summary:
            values.update(prompt=values["prompt"][:256], result=None)
        return model.model_validate(values)

    def _id(self, value, pattern=JOB_ID):
        """查询入口也验证标识，非法输入不能形成任意 SQL 参数语义。"""
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise AiError("JOB_INVALID_ID", status_code=422)

    def _owned(self, connection, owner, id):
        """任务查找必须同时匹配机器人、会话和发起人。"""
        self._id(id)
        row = query(
            connection,
            "SELECT * FROM agent_bot_job WHERE id=%s AND owner_key=%s",
            (id, owner.owner_key),
            one=True,
        )
        if row is None:
            raise AiError("JOB_NOT_FOUND", status_code=404)
        return row

    def _locked_job(self, connection, id):
        """周期先锁首条任务再锁本次执行，使确认、取消和领取采用相同锁顺序。"""
        row = query(connection, "SELECT * FROM agent_bot_job WHERE id=%s", (id,), one=True)
        if row is None:
            return None
        root = row["schedule_id"] or id
        query(connection, "SELECT id FROM agent_bot_job WHERE id=%s FOR UPDATE",
              (root,), one=True)
        return query(connection, "SELECT * FROM agent_bot_job WHERE id=%s FOR UPDATE",
                     (id,), one=True)

    @staticmethod
    def _stop_repeat(connection, row):
        """失败或取消关闭整个周期，保留已发生的执行结果和投递回执。"""
        if row["schedule_id"] is not None:
            query(connection, "UPDATE agent_bot_job SET repeat_enabled=0 WHERE schedule_id=%s",
                  (row["schedule_id"],))

    def _schedule(self, command, now):
        """只为新任务验证绝对时间，已创建请求的重放不重新排期。"""
        try:
            run_at = (
                now + timedelta(seconds=command.delay_seconds)
                if command.delay_seconds is not None
                else datetime.fromisoformat(command.run_at.replace("Z", "+00:00"))
            )
            if command.run_at is not None:
                if run_at.tzinfo is None:
                    raise ValueError("timezone required")
                run_at = run_at.astimezone(timezone.utc).replace(tzinfo=None)
            if not now < run_at <= now + timedelta(days=365):
                raise ValueError("schedule out of range")
        except (ValueError, OverflowError) as error:
            raise AiError("JOB_TIME_INVALID", status_code=422) from error
        return run_at

    async def create(self, scope, command):
        """所有者行锁保护配额，数据库唯一键保护一次请求只创建一次。"""
        if command.action != "create":
            raise AiError("JOB_COMMAND_INVALID", status_code=422)

        def write(connection):
            """先锁所有者再读取活动任务，避免可重复读快照导致配额竞争。"""
            with connection.cursor() as cursor:
                # 重复键更新取得排他锁，避免重复 INSERT 的共享锁升级发生竞争。
                cursor.execute(
                    "INSERT INTO agent_bot_job_owner (owner_key) VALUES (%s) "
                    "ON DUPLICATE KEY UPDATE owner_key=VALUES(owner_key)",
                    (scope.owner_key,),
                )
            query(
                connection,
                "SELECT owner_key FROM agent_bot_job_owner WHERE owner_key=%s FOR UPDATE",
                (scope.owner_key,),
                one=True,
            )
            existing = query(
                connection,
                "SELECT * FROM agent_bot_job WHERE deduplication_key=%s",
                (scope.deduplication_key,),
                one=True,
            )
            if existing:
                return self._view(existing)
            now = self.now()
            run_at = self._schedule(command, now)
            # 配额由所有者锁保护；周期根不再加锁，避免与确认时根锁后插入的顺序交叉。
            active = query(
                connection,
                "SELECT id FROM agent_bot_job WHERE owner_key=%s AND "
                "((schedule_id IS NULL AND status IN ('PENDING','RUNNING')) "
                "OR (schedule_id=id AND repeat_enabled=1))",
                (scope.owner_key,),
            )
            if len(active) >= 50:
                raise AiError("JOB_ACTIVE_LIMIT", status_code=409)
            id = uuid.uuid4().hex
            values = {
                "id": id,
                "owner_key": scope.owner_key,
                "deduplication_key": scope.deduplication_key,
                **scope.model_dump(exclude={"request_id"}),
                "prompt": command.prompt.strip(),
                "status": "PENDING",
                "result": None,
                "error_code": None,
                "run_at": run_at,
                "created_at": now,
                "started_at": None,
                "completed_at": None,
                "delivered_at": None,
                "schedule_id": id if command.repeat_interval_seconds is not None else None,
                "repeat_interval_seconds": command.repeat_interval_seconds,
                "repeat_enabled": command.repeat_interval_seconds is not None,
            }
            if values["execution_context"] is not None:
                values["execution_context"] = json.dumps(values["execution_context"])
            with connection.cursor() as cursor:
                cursor.execute(
                    f"INSERT INTO agent_bot_job ({','.join(values)}) "
                    f"VALUES ({','.join(['%s'] * len(values))})",
                    tuple(values.values()),
                )
            return self._view(values)

        return await self.run(write, write=True)

    async def get(self, owner, id):
        """读取当前所有者的一项完整状态。"""
        return await self.run(lambda connection: self._view(self._owned(connection, owner, id)))

    async def list_owned(self, owner):
        """只返回最近二十条摘要，避免大结果挤占模型上下文。"""
        return await self.run(
            lambda connection: tuple(
                self._view(row, summary=True)
                for row in query(
                    connection,
                    "SELECT * FROM agent_bot_job WHERE owner_key=%s "
                    "ORDER BY created_at DESC,id DESC LIMIT 20",
                    (owner.owner_key,),
                )
            )
        )

    async def cancel(self, owner, id, *, expected_status=None):
        """取消只阻止后续结果发布，不声称撤回已经发生的模型费用。"""
        self._id(id)

        def write(connection):
            """同一事务内验证归属并条件更新，终态任务保持原状态。"""
            row = self._locked_job(connection, id)
            if row is None or row['owner_key'] != owner.owner_key:
                raise AiError('JOB_NOT_FOUND', status_code=404)
            if expected_status is not None and row['status'] != expected_status:
                raise AiError('JOB_STATE_CONFLICT', status_code=409)
            self._stop_repeat(connection, row)
            # 首次执行成功后仍可取消整个周期；原成功结果保持可审计。
            root = row['schedule_id'] or id
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE agent_bot_job SET status='CANCELLED',completed_at=%s "
                    "WHERE (id=%s OR schedule_id=%s) AND status IN ('PENDING','RUNNING')",
                    (self.now(), root, root),
                )
                cursor.execute(
                    "UPDATE agent_bot_job_attempt SET status='CANCELLED',completed_at=%s "
                    "WHERE job_id IN (SELECT id FROM agent_bot_job WHERE id=%s OR schedule_id=%s) "
                    "AND status='RUNNING'",
                    (self.now(), root, root),
                )
            return self._view(self._owned(connection, owner, id))

        return await self.run(write, write=True)

    async def claim_due(self):
        """领取到期或租约过期的任务，中断最多恢复至三次执行。"""
        now = self.now()

        def write(connection):
            """数据库决定唯一执行者，模型调用在提交抢占后开始。"""
            row = query(
                connection,
                "SELECT * FROM agent_bot_job WHERE (status='PENDING' AND run_at<=%s) "
                "OR (status='RUNNING' AND started_at<=%s) "
                "ORDER BY run_at,id LIMIT 1",
                (now, now - timedelta(seconds=LEASE_SECONDS)),
                one=True,
            )
            if row is None:
                return None
            row = self._locked_job(connection, row['id'])
            started = row['started_at']
            if isinstance(started, str):
                started = datetime.fromisoformat(started)
            # 候选查询不持锁；重新核对刚取得的状态，另一领取者可能已先开始。
            if not (row['status'] == 'PENDING' or (
                row['status'] == 'RUNNING' and started <= now - timedelta(seconds=LEASE_SECONDS)
            )):
                return None
            attempts = query(
                # 候选查询已建立快照；当前读才能计入等待根锁期间刚提交的执行次数。
                connection, "SELECT id FROM agent_bot_job_attempt WHERE job_id=%s FOR UPDATE",
                (row["id"],),
            )
            token = uuid.uuid4().hex
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE agent_bot_job_attempt SET status='INTERRUPTED',completed_at=%s,"
                    "error_code='EXECUTION_INTERRUPTED' WHERE job_id=%s AND status='RUNNING'",
                    (now, row["id"]),
                )
                if len(attempts) >= MAX_ATTEMPTS:
                    self._stop_repeat(connection, row)
                    cursor.execute(
                        "UPDATE agent_bot_job SET status='FAILED',completed_at=%s,"
                        "error_code='RECOVERY_LIMIT_REACHED' WHERE id=%s",
                        (now, row["id"]),
                    )
                    return None
                cursor.execute(
                    "INSERT INTO agent_bot_job_attempt "
                    "(id,job_id,status,started_at,lease_expires_at) "
                    "VALUES (%s,%s,'RUNNING',%s,%s)",
                    (token, row["id"], now, now + timedelta(seconds=LEASE_SECONDS)),
                )
                cursor.execute(
                    "UPDATE agent_bot_job SET status='RUNNING',started_at=%s,"
                    "error_code=NULL,completed_at=NULL WHERE id=%s",
                    (now, row["id"]),
                )
            row["status"] = "RUNNING"
            row["lease_token"] = token
            return self._view(row, internal=True)

        return await self.run(write, write=True)

    async def lease_active(self, id, lease_token):
        """工具副作用前检查任务未取消且本执行器仍持有有效租约。"""
        self._id(id)
        self._id(lease_token)
        return await self.run(lambda connection: query(
            connection,
            "SELECT j.id FROM agent_bot_job j JOIN agent_bot_job_attempt a ON a.job_id=j.id "
            "WHERE j.id=%s AND j.status='RUNNING' AND a.id=%s AND a.status='RUNNING' "
            "AND a.lease_expires_at>%s", (id, lease_token, self.now()), one=True,
        ) is not None)

    async def finish(self, id, *, lease_token, result=None, error_code=None):
        """仅有效租约能提交结果；中断回到待执行，取消和旧租约不能覆盖新状态。"""
        self._id(id)
        self._id(lease_token)
        if error_code is None and (
            not isinstance(result, str) or not result.strip() or len(result) > 64000
        ):
            raise AiError("JOB_RESULT_INVALID", status_code=502)

        def write(connection):
            """先锁任务再检查租约，与领取、取消共用相同锁顺序。"""
            now = self.now()
            job = self._locked_job(connection, id)
            attempt = query(
                connection, "SELECT id FROM agent_bot_job_attempt WHERE id=%s AND job_id=%s "
                "AND status='RUNNING' AND lease_expires_at>%s",
                (lease_token, id, now), one=True,
            )
            if job is None or job["status"] != "RUNNING" or attempt is None:
                return False
            interrupted = error_code == "EXECUTION_INTERRUPTED"
            status = "PENDING" if interrupted else "FAILED" if error_code else "SUCCEEDED"
            if error_code and not interrupted:
                self._stop_repeat(connection, job)
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE agent_bot_job_attempt SET status=%s,error_code=%s,completed_at=%s "
                    "WHERE id=%s",
                    ("INTERRUPTED" if interrupted else status, error_code, now, lease_token),
                )
                cursor.execute(
                    "UPDATE agent_bot_job SET status=%s,result=%s,error_code=%s,completed_at=%s "
                    "WHERE id=%s AND status='RUNNING'",
                    (
                        status,
                        None if error_code else result,
                        error_code,
                        None if interrupted else now,
                        id,
                    ),
                )
            return True

        return await self.run(write, write=True)

    async def pending_results(self, bot_id, after_id=None):
        """只读读取一页成功未确认结果，不以轮询替代投递确认。"""
        self._id(bot_id, QQ_ID)
        if after_id is not None:
            self._id(after_id)
        return await self.run(
            lambda connection: tuple(
                self._view(row)
                for row in query(
                    connection,
                    "SELECT * FROM agent_bot_job WHERE bot_id=%s AND status='SUCCEEDED' "
                    "AND delivered_at IS NULL AND id>%s ORDER BY id LIMIT 10",
                    (bot_id, after_id or ""),
                )
            )
        )

    @staticmethod
    def _series_id(row):
        """把周期执行映射到首条任务，单次任务仍使用自身 ID。"""
        return row['schedule_id'] or row['id']

    @staticmethod
    def _row_time(row, key):
        """读取数据库时间并统一成可比较的无时区 UTC 值。"""
        value = row[key]
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        return value

    @classmethod
    def _iso_time(cls, row, key):
        """把可空数据库时间序列化为管理接口使用的 UTC ISO 字符串。"""
        value = row[key]
        return (
            cls._row_time(row, key).replace(tzinfo=timezone.utc).isoformat()
            if value is not None else None
        )

    def _series_rows(self, connection, series_id):
        """读取一个周期的全部执行行，页面只读聚合不改变任务状态。"""
        return query(
            connection,
            "SELECT * FROM agent_bot_job WHERE id=%s OR schedule_id=%s "
            "ORDER BY created_at,id",
            (series_id, series_id),
        )

    def _series_latest(self, rows):
        """取最后一次执行；创建时间相同再用 ID 保证稳定排序。"""
        return max(rows, key=lambda row: (self._row_time(row, 'created_at'), row['id']))

    def _series_current(self, rows):
        """取页面应显示的状态：执行中优先，其次是最近已完成执行。"""
        running = [row for row in rows if row['status'] == 'RUNNING']
        if running:
            return max(running, key=lambda row: (self._row_time(row, 'created_at'), row['id']))
        completed = [row for row in rows if row['status'] != 'PENDING']
        return self._series_latest(completed or rows)

    def _series_summary(self, rows):
        """构造管理页的一条周期摘要，保留最近执行和下次计划时间。"""
        root = next((row for row in rows if row['id'] == self._series_id(row)), rows[0])
        current = self._series_current(rows)
        active = [row for row in rows if row['status'] in {'PENDING', 'RUNNING'}]
        planned = min(active, key=lambda row: (self._row_time(row, 'run_at'), row['id'])) \
            if active else current
        item = self._view(root, summary=True).model_dump(mode='json')
        item.update(
            id=self._series_id(root),
            status=current['status'],
            error_code=current['error_code'],
            run_at=self._iso_time(planned, 'run_at'),
            created_at=self._iso_time(root, 'created_at'),
            started_at=self._iso_time(current, 'started_at'),
            completed_at=self._iso_time(current, 'completed_at'),
            delivered_at=self._iso_time(current, 'delivered_at'),
            schedule_id=root['schedule_id'],
            repeat_interval_seconds=root['repeat_interval_seconds'],
            repeat_enabled=any(row['repeat_enabled'] for row in rows),
            execution_count=sum(row['started_at'] is not None for row in rows),
            last_execution_id=current['id'],
            last_execution_status=current['status'],
            pending_count=sum(row['status'] == 'PENDING' for row in rows),
        )
        item.update(agent_code=root['agent_code'], model=root['model'])
        return item

    async def admin_list(self, *, page=1, limit=20, status=None):
        """认证管理端按周期分页查询，不把周期的每次执行误显示为新任务。"""
        if page < 1 or not 1 <= limit <= 100 or status not in {
            None, 'PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED',
        }:
            raise AiError('JOB_COMMAND_INVALID', status_code=422)

        def read(connection):
            """按每个周期最后一次执行分页，再读取该周期全部历史摘要。"""
            series = "COALESCE(current.schedule_id,current.id)"
            current_priority = (
                "CASE current.status WHEN 'RUNNING' THEN 3 WHEN 'PENDING' THEN 1 ELSE 2 END"
            )
            newer_priority = (
                "CASE newer.status WHEN 'RUNNING' THEN 3 WHEN 'PENDING' THEN 1 ELSE 2 END"
            )
            latest = (
                " FROM agent_bot_job current WHERE NOT EXISTS ("
                "SELECT 1 FROM agent_bot_job newer WHERE "
                "(newer.id=COALESCE(current.schedule_id,current.id) "
                "OR newer.schedule_id=COALESCE(current.schedule_id,current.id)) "
                f"AND ({newer_priority}>{current_priority} OR "
                f"({newer_priority}={current_priority} AND (newer.created_at>current.created_at OR "
                "(newer.created_at=current.created_at AND newer.id>current.id)))) )"
            )
            filter_sql = ' AND current.status=%s' if status else ''
            filter_args = (status,) if status else ()
            total = query(
                connection, 'SELECT COUNT(*) AS total' + latest + filter_sql, filter_args, one=True,
            )['total']
            latest_rows = query(
                connection,
                'SELECT current.id,' + series + ' AS series_id' + latest + filter_sql
                + ' ORDER BY current.created_at DESC,current.id DESC LIMIT %s OFFSET %s',
                (*filter_args, limit, (page - 1) * limit),
            )
            if not latest_rows:
                return {'items': [], 'total': total}
            series_ids = [row['series_id'] for row in latest_rows]
            clauses = ' OR '.join('(id=%s OR schedule_id=%s)' for _ in series_ids)
            args = tuple(value for series_id in series_ids for value in (series_id, series_id))
            rows = query(
                connection,
                'SELECT id,bot_id,session_id,sender_id,scene,group_id,model,agent_code,'
                'CASE WHEN schedule_id IS NULL OR id=schedule_id THEN execution_context '
                'ELSE NULL END AS execution_context,'
                'CASE WHEN schedule_id IS NULL OR id=schedule_id THEN prompt ELSE \'\' END '
                'AS prompt,status,NULL AS result,error_code,run_at,created_at,started_at,'
                'completed_at,delivered_at,schedule_id,repeat_interval_seconds,repeat_enabled '
                'FROM agent_bot_job WHERE ' + clauses + ' ORDER BY created_at,id', args,
            )
            grouped = {series_id: [] for series_id in series_ids}
            for row in rows:
                grouped.setdefault(self._series_id(row), []).append(row)
            return {
                'items': [self._series_summary(grouped[series_id]) for series_id in series_ids],
                'total': total,
            }
        return await self.run(read)

    async def admin_cancel(self, id, *, expected_status):
        """管理员取消所见活动任务，复用原取消与租约失效规则，拒绝陈旧状态。"""
        self._id(id)

        def read(connection):
            """管理认证允许跨所有者查看，周期按最后一次执行校验所见状态。"""
            row = query(connection, 'SELECT * FROM agent_bot_job WHERE id=%s', (id,), one=True)
            if row is None:
                raise AiError('JOB_NOT_FOUND', status_code=404)
            rows = self._series_rows(connection, self._series_id(row))
            current = self._series_current(rows)
            if current['status'] != expected_status or not (
                current['status'] in {'PENDING', 'RUNNING'} or any(
                    item['repeat_enabled'] for item in rows
                )
            ):
                raise AiError('JOB_STATE_CONFLICT', status_code=409)
            from agent_bot.jobs.contracts import JobOwner

            return (
                JobOwner.model_validate({key: current[key] for key in JobOwner.model_fields}),
                current['id'],
            )
        owner, current_id = await self.run(read)
        return await self.cancel(owner, current_id, expected_status=expected_status)

    async def inspect(self, id):
        """本机运维入口按执行 ID 读取当前任务和该次重试历史。"""
        self._id(id)

        def read(connection):
            """保留命令行按单次执行检查的原有语义。"""
            row = query(connection, "SELECT * FROM agent_bot_job WHERE id=%s", (id,), one=True)
            if row is None:
                raise AiError("JOB_NOT_FOUND", status_code=404)
            return {
                "job": self._view(row).model_dump(mode="json", by_alias=True),
                "delivered_at": row["delivered_at"],
                "attempts": query(
                    connection, "SELECT * FROM agent_bot_job_attempt WHERE job_id=%s "
                    "ORDER BY started_at,id", (id,),
                ),
            }

        return await self.run(read)

    async def admin_inspect_series(self, id):
        """管理页面按周期读取每次调用结果与重试审计，不暴露内部授权。"""
        self._id(id)

        def read(connection):
            """周期历史与状态在同一只读事务中返回。"""
            row = query(connection, "SELECT * FROM agent_bot_job WHERE id=%s", (id,), one=True)
            if row is None:
                raise AiError("JOB_NOT_FOUND", status_code=404)
            series_id = self._series_id(row)
            rows = self._series_rows(connection, series_id)
            latest = self._series_current(rows)
            history = []
            for item in rows:
                if item['started_at'] is None:
                    continue
                history.append({
                    "id": item["id"],
                    "status": item["status"],
                    "run_at": self._iso_time(item, "run_at"),
                    "created_at": self._iso_time(item, "created_at"),
                    "started_at": self._iso_time(item, "started_at"),
                    "completed_at": self._iso_time(item, "completed_at"),
                    "delivered_at": self._iso_time(item, "delivered_at"),
                    "result": item["result"],
                    "error_code": item["error_code"],
                })
            return {
                "job": self._view(latest).model_dump(mode="json", by_alias=True) | {
                    "id": series_id,
                },
                "delivered_at": latest["delivered_at"],
                "next_run_at": next((
                    self._iso_time(item, 'run_at') for item in rows
                    if item['status'] == 'PENDING'
                ), None),
                "history": history,
                "attempts": query(
                    connection, "SELECT * FROM agent_bot_job_attempt WHERE job_id IN ("
                    + ",".join("%s" for _ in rows) + ") ORDER BY started_at,id",
                    tuple(item["id"] for item in rows),
                ),
            }

        return await self.run(read)

    async def acknowledge(self, bot_id, id):
        """确认成功投递后原子安排下一次，重复确认和旧周期回执不新增任务。"""
        self._id(bot_id, QQ_ID)
        self._id(id)

        def write(connection):
            """周期根锁串行化取消与确认；每次执行独立身份避免队列去重吞掉后续结果。"""
            row = self._locked_job(connection, id)
            if row is None or row['bot_id'] != bot_id or row['status'] != 'SUCCEEDED' or (
                row['delivered_at'] is not None
            ):
                return
            now = self.now()
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE agent_bot_job SET delivered_at=%s WHERE id=%s AND bot_id=%s "
                    "AND status='SUCCEEDED' AND delivered_at IS NULL",
                    (now, id, bot_id),
                )
            if row['repeat_enabled']:
                self._schedule_next(connection, row, now)

        await self.run(write, write=True)

    def _schedule_next(self, connection, row, now):
        """沿原计划时间计算下一次，跳过离线及执行期间错过的周期，不并发补发。"""
        planned = row['run_at']
        if isinstance(planned, str):
            planned = datetime.fromisoformat(planned)
        interval = timedelta(seconds=row['repeat_interval_seconds'])
        next_at = planned + interval * (max(0, (now - planned) // interval) + 1)
        values = {key: row[key] for key in (
            'owner_key', 'bot_id', 'session_id', 'sender_id', 'scene', 'group_id',
            'model', 'agent_code', 'execution_context', 'system_prompt', 'prompt',
            'schedule_id', 'repeat_interval_seconds', 'repeat_enabled',
        )}
        values.update(
            id=uuid.uuid4().hex,
            deduplication_key=hashlib.sha256(
                f"schedule:{row['schedule_id']}:{next_at.isoformat()}".encode(),
            ).hexdigest(),
            status='PENDING', result=None, error_code=None, run_at=next_at,
            created_at=now, started_at=None, completed_at=None, delivered_at=None,
        )
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO agent_bot_job ({','.join(values)}) "
                f"VALUES ({','.join(['%s'] * len(values))})", tuple(values.values()),
            )
