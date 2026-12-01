"""反思详情用真实临时库验收观察快照、执行回执与失败状态，不访问外部模型。"""

import json
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.autonomy.conftest import profile_body

from agent_bot.ai.errors import AiError
from agent_bot.autonomy.contracts import EpisodeCreate, Step, TaskCreate
from agent_bot.autonomy.service import AutonomyService, memory_identity
from agent_bot.autonomy.store import AutonomyStore
from agent_bot.services.tagged_memory import MemoryArguments


async def create_profile(store, **policy):
    """只开放本次测试所需的反思和文字步骤，预算使用显式离线价格。"""
    return await store.create_profile(profile_body(
        paused=False, model="model:1", input_cost_per_million=1, output_cost_per_million=1,
        daily_cost_limit=10, max_attempts=1, allowed_actions=("reflect", "draft"), **policy,
    ))


async def test_reflection_persists_actual_input_and_real_task_results(store, memories, clock):
    """重启后仍读取裁剪后的当时输入，新增事件不混入旧快照，反思自身不算待办。"""
    profile = await create_profile(store)
    id = profile["id"]
    source = await store.create_task(id, TaskCreate(
        request_id="completed", goal="核对部署版本", steps=(Step(action="draft"),),
    ))
    claim = await store.claim(id)
    await store.finish(id, claim["id"], claim["lease_token"], output="已核对版本，仍缺部署地址")
    pending = await store.create_task(id, TaskCreate(
        request_id="later", goal="明日补齐地址", steps=(Step(action="draft"),),
        run_at=clock[0] + timedelta(days=1),
    ))
    await store.ingest(id, EpisodeCreate(
        event_id="source", text="部署地址尚未提供。" * 100, occurred_at=clock[0],
    ))
    identity = replace(memory_identity(profile["owner"]), source_text="部署前需核对版本")
    memories.execute(identity, MemoryArguments(action="save", scope="user", key="部署流程",
        content="部署前需核对版本", tags=("部署",), source_excerpt="部署前需核对版本"))
    reflection = await store.create_task(id, TaskCreate(
        request_id="reflect", goal="观察待办", steps=(Step(action="reflect"),),
    ))
    ai = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content=json.dumps({
        "reflection": "版本核对已有结果，暂不重复创建地址任务。", "reason": "地址补齐任务已排期。",
        "decision": "sleep", "wake_after_seconds": 3600,
    }))))
    assert await AutonomyService(store, memories, ai).run_once(id)
    data = json.loads(ai.complete.await_args.args[0].prompt)
    assert data["recent_results"][0]["task_id"] == source["id"]
    assert data["recent_results"][0]["evidence"] == "已核对版本，仍缺部署地址"
    assert [item["id"] for item in data["open_intents"]] == [pending["id"]]
    assert data["recent_events"][0]["truncated"] is True
    assert data["recent_memory"][0]["content"] == "部署前需核对版本"
    assert len(ai.complete.await_args.args[0].messages[0].content) + len(
        ai.complete.await_args.args[0].prompt) <= 8000
    await store.ingest(id, EpisodeCreate(
        event_id="after", text="此消息晚于反思", occurred_at=clock[0],
    ))
    restored = AutonomyStore(store.params, connect=store.connect, clock=store.clock,
                             secret="offline-autonomy-secret")
    saved = next(item for item in (await restored.task_page(id))["items"]
                 if item["id"] == reflection["id"])
    assert saved["reflection_context"] == data
    assert saved["reflection_setup"]["identity"] == profile["identity"]
    assert saved["reflection_setup"]["agent_role"] == ""
    assert set(saved["reflection_setup"]) == {
        "identity", "agent_role", "agent_personality", "habits",
    }
    assert profile["identity"]["role"] in ai.complete.await_args.args[0].messages[0].content
    assert "此消息晚于反思" not in json.dumps(saved, ensure_ascii=False)
    assert saved["reflection_result"] == {
        "outcome": "sleep", "task_id": None,
        "next_wake_at": (clock[0] + timedelta(hours=1)).isoformat(),
    }
    conversation = next(item["task"] for item in (await restored.conversations(id))["items"]
                        if item["task"] and item["task"]["id"] == reflection["id"])
    assert conversation["reflection_context"] == data
    assert conversation["reflection_setup"] == saved["reflection_setup"]


@pytest.mark.parametrize("enabled,decision,outcome", [
    (True, "create_task", "task_created"),
    (False, "create_task", "intent_disabled"),
    (False, "ask_user", "awaiting_user"),
])
async def test_reflection_receipt_distinguishes_suggestion_and_action(
    store, memories, enabled, decision, outcome,
):
    """有建议不等于有行动；等待用户只记录问题，不能伪造已发送或已完成。"""
    profile = await create_profile(store, self_cycle_enabled=True, self_intent_discovery=enabled)
    ai = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content=json.dumps({
        "reflection": "缺少部署地址", "decision": decision,
        "intent": "整理部署资料", "question": "请提供部署地址。",
    }))))
    await store.wake(profile['id'])
    assert await AutonomyService(store, memories, ai).run_once(profile["id"])
    tasks = await store.tasks(profile["id"])
    cycle = next(item for item in tasks if item["kind"] == "self_cycle")
    assert cycle["reflection_context"]["open_intents"] == []
    assert cycle["reflection_result"]["outcome"] == outcome
    children = [item for item in tasks if item["kind"] == "self_intent"]
    assert bool(children) is (outcome == "task_created")
    if children:
        assert cycle["reflection_result"]["task_id"] == children[0]["id"]
        assert children[0]["status"] == "pending"
    else:
        assert cycle["reflection_result"]["task_id"] is None
    assert cycle["outputs"][0]["decision"] == decision
    assert (await store.get_profile(profile["id"]))["usage"]["reserved_cost"] == pytest.approx(
        (34000 + ai.complete.await_args.args[0].options.max_tokens) / 1_000_000,
    )


@pytest.mark.parametrize("trigger", ["message", "cron", "manual"])
async def test_self_cycle_runs_again_within_the_same_policy_interval(
    store, memories, clock, trigger,
):
    """仅选定的信号触发演讲；同一分钟不重复，手动可在非 Cron 分钟立即唤醒。"""
    profile = await create_profile(store, self_cycle_enabled=True)
    profile_id = profile["id"]
    ai = SimpleNamespace(complete=AsyncMock(side_effect=[
        SimpleNamespace(content='{"reflection":"第一轮", "wake_after_seconds":300}'),
        SimpleNamespace(content='{"reflection":"第二轮", "wake_after_seconds":300}'),
    ]))
    service = AutonomyService(store, memories, ai)
    cron = None if trigger == 'message' else '*/5 * * * *'
    if trigger == 'message':
        assert not await service.run_once(profile_id)
        await store.ingest(profile_id, EpisodeCreate(
            event_id='real-one', text='新的真人发言', occurred_at=clock[0],
        ))
    assert await service.run_once(profile_id, reflection_cron=cron)
    assert not await service.run_once(profile_id, reflection_cron=cron)
    clock[0] += timedelta(seconds=60)
    await store.ingest(profile_id, EpisodeCreate(
        event_id='third-party', text='引用内容', occurred_at=clock[0], source='third_party',
    ))
    if cron is not None:
        await store.ingest(profile_id, EpisodeCreate(
            event_id='real-cron', text='未到 Cron 时的真人发言', occurred_at=clock[0],
        ))
    assert not await service.run_once(profile_id, reflection_cron=cron)
    if trigger == 'manual':
        await store.wake(profile_id)
    elif trigger == 'cron':
        clock[0] += timedelta(seconds=240)
    else:
        await store.ingest(profile_id, EpisodeCreate(
            event_id='real-two', text='另一条真人发言', occurred_at=clock[0],
        ))
    assert await service.run_once(profile_id, reflection_cron=cron)
    assert not await service.run_once(profile_id, reflection_cron=cron)
    tasks = await store.tasks(profile_id)
    assert len(tasks) == ai.complete.await_count == 2
    assert all(task["kind"] == "self_cycle" and task["status"] == "succeeded" for task in tasks)
    assert (await store.get_profile(profile_id))["state"]["latest_reflection"] == "第二轮"
    audit = (await store.audit(profile_id))["items"]
    assert {row["subject_id"] for row in audit if row["kind"] == "self_cycle_wakeup"} == {
        task["id"] for task in tasks
    }


async def test_failed_reflection_preserves_observation_without_fabricated_conclusion(
    store, memories, clock,
):
    """模型失败只保留当时输入；轮询不重建，旧租约也不能覆盖已结束任务。"""
    clock[0] += timedelta(minutes=59)
    profile = await create_profile(store, self_cycle_enabled=True)
    ai = SimpleNamespace(complete=AsyncMock(side_effect=AiError("OFFLINE_MODEL_FAILED")))
    service = AutonomyService(store, memories, ai)
    await store.wake(profile['id'])
    assert await service.run_once(profile["id"])
    clock[0] += timedelta(minutes=2)
    assert not await service.run_once(profile["id"])
    ai.complete.assert_awaited_once()
    saved = (await store.tasks(profile["id"]))[0]
    assert saved["status"] == "failed" and saved["outputs"] == []
    assert saved["reflection_context"] == json.loads(ai.complete.await_args.args[0].prompt)
    assert "reflection_result" not in saved
    with pytest.raises(AiError, match="AUTONOMY_CONFLICT"):
        await store.save_reflection_context({**saved, "lease_token": "old"}, {"fake": True})
