"""用独立事务与可推进时钟验证周期任务、独立回执、失败停止及跨天调度。"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from tests.jobs.test_store import create, scope

from agent_bot.ai.errors import AiError
from agent_bot.jobs.contracts import JobCommand
from agent_bot.jobs.store import JobStore


@pytest.mark.parametrize('interval', [True, 1.5, 0, 59, 31536001])
def test_invalid_repeat_interval_is_rejected(interval):
    """周期使用整秒并限制一分钟至一年，不能隐式转换非法频率。"""
    with pytest.raises(ValidationError):
        create(repeatIntervalSeconds=interval)


def test_noncreation_cannot_change_recurrence():
    """查询或取消不能通过混杂参数悄悄修改周期。"""
    with pytest.raises(ValidationError):
        JobCommand(action='cancel', jobId='a' * 32, repeatIntervalSeconds=86400)


async def test_daily_recurrence_survives_restart_and_uses_independent_execution_ids(
    job_store, job_clock, job_database,
):
    """跨北京时间日期排期，每次确认生成新任务及新恢复计数，旧回执不能重复排期。"""
    first = await job_store.create(scope(), create(
        delaySeconds=None, runAt='2026-10-13T08:00:00+08:00', repeatIntervalSeconds=86400,
    ))
    assert first.run_at == datetime(2026, 10, 13, tzinfo=timezone.utc)
    assert first.schedule_id == first.id and first.repeat_enabled
    seen = set()
    for day in range(4):
        job_clock[0] = first.run_at + timedelta(days=day)
        # 重建仓库实例，周期只依赖持久记录，无进程内计时器。
        job_store = JobStore(job_store.params, connect=job_database.connect,
                             clock=lambda: job_clock[0])
        record = await job_store.claim_due()
        assert record.id not in seen and record.schedule_id == first.id
        seen.add(record.id)
        assert await job_store.finish(record.id, lease_token=record.lease_token, result='早安')
        assert await job_store.claim_due() is None
        await asyncio.gather(*(job_store.acknowledge('10001', record.id) for _ in range(3)))
        pending = [row for row in await job_store.list_owned(scope()) if row.status == 'PENDING']
        assert len(pending) == 1
        assert pending[0].run_at == first.run_at + timedelta(days=day + 1)
        assert pending[0].repeat_interval_seconds == 86400
    assert len(seen) == 4


async def test_late_delivery_skips_missed_intervals_and_keeps_original_anchor(job_store, job_clock):
    """投递延迟不产生重叠或补发积压，下一次保持原计划锚点。"""
    first = await job_store.create(scope(), create(repeatIntervalSeconds=60))
    job_clock[0] += timedelta(seconds=1)
    record = await job_store.claim_due()
    await job_store.finish(record.id, lease_token=record.lease_token, result='问候')
    job_clock[0] += timedelta(seconds=190)
    assert await job_store.claim_due() is None
    await job_store.acknowledge('90009', first.id)
    assert len(await job_store.list_owned(scope())) == 1
    await job_store.acknowledge('10001', first.id)
    pending = next(row for row in await job_store.list_owned(scope()) if row.status == 'PENDING')
    assert pending.run_at == first.run_at + timedelta(seconds=240)


@pytest.mark.parametrize('cancel_first', [False, True])
async def test_cancel_and_ack_race_stops_entire_series(job_store, job_clock, cancel_first):
    """从已成功首条取消周期，无论确认先后都不会留下活动子任务。"""
    first = await job_store.create(scope(), create(repeatIntervalSeconds=60))
    job_clock[0] += timedelta(seconds=1)
    record = await job_store.claim_due()
    await job_store.finish(record.id, lease_token=record.lease_token, result='完成')
    with pytest.raises(AiError, match='JOB_NOT_FOUND'):
        await job_store.cancel(scope(sender_id='90009'), first.id)
    operations = [job_store.cancel(scope(), first.id), job_store.acknowledge('10001', first.id)]
    await asyncio.gather(*(operations if cancel_first else reversed(operations)))
    rows = await job_store.list_owned(scope())
    assert all(not row.repeat_enabled for row in rows)
    assert all(row.status not in {'PENDING', 'RUNNING'} for row in rows)
    assert (await job_store.get(scope(), first.id)).status == 'SUCCEEDED'
    job_clock[0] += timedelta(days=2)
    assert await job_store.claim_due() is None


async def test_cancelling_child_invalidates_lease_and_stops_root(job_store, job_clock):
    """任一次执行都能停止周期，迟到结果不能发布或重新安排下一次。"""
    first = await job_store.create(scope(), create(repeatIntervalSeconds=60))
    job_clock[0] += timedelta(seconds=1)
    record = await job_store.claim_due()
    await job_store.finish(record.id, lease_token=record.lease_token, result='第一轮')
    await job_store.acknowledge('10001', first.id)
    job_clock[0] += timedelta(seconds=60)
    child = await job_store.claim_due()
    await job_store.cancel(scope(), child.id)
    assert not await job_store.finish(child.id, lease_token=child.lease_token, result='迟到')
    assert not (await job_store.get(scope(), first.id)).repeat_enabled
    assert (await job_store.get(scope(), child.id)).status == 'CANCELLED'


@pytest.mark.parametrize('recovery_exhausted', [False, True])
async def test_failure_stops_recurrence_and_preserves_error(
    job_store, job_clock, recovery_exhausted,
):
    """明确失败和恢复次数耗尽都停止整个周期，普通中断仍可按原规则恢复。"""
    first = await job_store.create(scope(), create(repeatIntervalSeconds=60))
    job_clock[0] += timedelta(seconds=1)
    if recovery_exhausted:
        for _ in range(3):
            assert (await job_store.claim_due()).id == first.id
            job_clock[0] += timedelta(minutes=6)
        assert await job_store.claim_due() is None
        code = 'RECOVERY_LIMIT_REACHED'
    else:
        record = await job_store.claim_due()
        await job_store.finish(record.id, lease_token=record.lease_token,
                               error_code='MODEL_EXECUTION_FAILED')
        code = 'MODEL_EXECUTION_FAILED'
    row = await job_store.get(scope(), first.id)
    assert row.status == 'FAILED' and row.error_code == code and not row.repeat_enabled
    await job_store.acknowledge('10001', first.id)
    assert len(await job_store.list_owned(scope())) == 1


async def test_acknowledgement_and_next_creation_roll_back_together(
    job_store, job_clock, monkeypatch,
):
    """下一次入库失败不能提前消费当前回执；重试同一确认可完整提交。"""
    first = await job_store.create(scope(), create(repeatIntervalSeconds=60))
    job_clock[0] += timedelta(seconds=1)
    record = await job_store.claim_due()
    await job_store.finish(record.id, lease_token=record.lease_token, result='完成')
    original = job_store._schedule_next

    def fail(*args):
        """只模拟本次排期写入失败，确保生产事务真实回滚。"""
        raise AiError('AI_DATABASE_UNAVAILABLE', status_code=503)

    monkeypatch.setattr(job_store, '_schedule_next', fail)
    with pytest.raises(AiError):
        await job_store.acknowledge('10001', first.id)
    assert len(await job_store.pending_results('10001')) == 1
    monkeypatch.setattr(job_store, '_schedule_next', original)
    await job_store.acknowledge('10001', first.id)
    assert len(await job_store.list_owned(scope())) == 2


async def test_recurring_quota_counts_successful_series_until_cancelled(job_store, job_clock):
    """成功但继续启用的周期占一项配额，历史执行不重复计数，关闭周期释放配额。"""
    first = await job_store.create(scope(), create(repeatIntervalSeconds=60))
    job_clock[0] += timedelta(seconds=1)
    record = await job_store.claim_due()
    await job_store.finish(record.id, lease_token=record.lease_token, result='完成')
    await job_store.acknowledge('10001', first.id)
    for index in range(49):
        await job_store.create(scope(f'r-{index}'), create())
    with pytest.raises(AiError, match='JOB_ACTIVE_LIMIT'):
        await job_store.create(scope('over'), create())
    await job_store.admin_cancel(first.id, expected_status='SUCCEEDED')
    assert (await job_store.create(scope('after'), create())).status == 'PENDING'
