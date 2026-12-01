"""经验学习使用隔离数据库和模型替身，验证来源、复用、效果提交与人工撤销闭环。"""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.autonomy.conftest import profile_body

from agent_bot.ai.errors import AiError
from agent_bot.autonomy.contracts import (
    EpisodeCreate,
    ExperienceDecision,
    Policy,
    ProfileUpdate,
    Step,
    TaskCreate,
)
from agent_bot.autonomy.service import AutonomyService
from agent_bot.autonomy.store import AutonomyStore


async def setup_learning(store, memories, *, reflection_cron=None):
    """完成一条有实际输出的文字任务，并由正常反思流程生成待验证经验。"""
    profile = await store.create_profile(profile_body(
        paused=False, model="model:1", input_cost_per_million=1, output_cost_per_million=1,
        daily_cost_limit=10, max_model_calls_per_day=30, max_attempts=1,
        allowed_actions=("draft", "reflect", "plan"), experience_learning=True,
        self_cycle_enabled=reflection_cron is not None,
    ))
    source = await store.create_task(profile["id"], TaskCreate(
        request_id="source", goal="整理部署资料", steps=(Step(action="draft"),),
    ))
    proposal = {
        "source_task_id": source["id"], "applicability": "整理部署资料",
        "method": ["先核对资料来源和更新时间，再整理部署步骤"],
        "caution": "资料不足时明确缺项", "evidence_excerpt": "已核对资料来源",
    }
    reflection = {"reflection": "形成待验证方法", "experience": proposal}
    ai = SimpleNamespace(complete=AsyncMock(side_effect=[
        SimpleNamespace(content="已核对资料来源，整理完成"),
        SimpleNamespace(content=json.dumps(reflection)),
    ]))
    service = AutonomyService(store, memories, ai)
    assert await service.run_once(profile["id"], reflection_cron=reflection_cron)
    if reflection_cron is None:
        await store.create_task(profile["id"], TaskCreate(
            request_id="reflection", goal="反思", steps=(Step(action="reflect"),),
        ))
    assert await service.run_once(profile["id"], reflection_cron=reflection_cron)
    assert ai.complete.await_count == 2
    prompt = json.loads(ai.complete.await_args.args[0].prompt)
    assert prompt["experience_sources"][0]["task_id"] == source["id"]
    items = await store.experiences(profile["id"])
    assert len(items) == 1 and items[0]["status"] == "candidate"
    return profile, source, items[0]


async def reference_task(store, memories, id, request_id):
    """真实组装模型提示词并登记引用，交由测试选择最终任务结果。"""
    await store.create_task(id, TaskCreate(
        request_id=request_id, goal="整理部署资料并检查遗漏", steps=(Step(action="draft"),),
    ))
    claim = await store.claim(id)
    ai = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content="整理完成")))
    await AutonomyService(store, memories, ai)._model(claim, "整理资料", {"goal": claim["goal"]})
    data = json.loads(ai.complete.await_args.args[0].prompt)
    assert data["task_experiences"][0]["source_task_id"]
    return claim


async def test_learning_reuse_and_outcome_survive_restart_once(store, memories):
    """生成经验不另加模型调用，重启后复用，重复提交不得累计效果或晋升为有效。"""
    profile, _, item = await setup_learning(store, memories)
    restored = AutonomyStore(store.params, connect=store.connect, clock=store.clock,
                             secret="offline-autonomy-secret")
    claim = await reference_task(restored, memories, profile["id"], "reuse")
    assert await restored.finish(profile["id"], claim["id"], claim["lease_token"], output="完成")
    assert not await restored.finish(
        profile["id"], claim["id"], claim["lease_token"], output="重复",
    )
    learned = (await store.experiences(profile["id"]))[0]
    assert learned["completed"] == 1 and learned["failed"] == 0
    assert learned["status"] == "candidate"
    assert await store.experiences(profile["id"], goal="推荐晚餐食谱") == []
    assert "experiences" not in await store.get_profile(profile["id"])
    assert learned["source_task_id"] == item["source_task_id"]


async def test_failed_references_retire_and_feedback_is_versioned(store, memories):
    """连续失败停用，人工重新试用产生新版本，旧页面和旧请求均不能覆盖。"""
    profile, _, item = await setup_learning(store, memories)
    for number in range(2):
        claim = await reference_task(store, memories, profile["id"], f"failure-{number}")
        await store.finish(profile["id"], claim["id"], claim["lease_token"], error="MODEL_FAILED")
    retired = (await store.experiences(profile["id"]))[0]
    assert retired["failed"] == 2 and retired["status"] == "retired"
    assert not await store.experiences(profile["id"], goal="整理部署资料")
    tested = await store.decide_experience(profile["id"], item["source_task_id"],
        ExperienceDecision(expected_revision=retired["revision"], decision="retest"))
    assert tested["revision"] == 3 and tested["status"] == "candidate"
    with pytest.raises(AiError, match="AUTONOMY_CONFLICT"):
        await store.decide_experience(profile["id"], item["source_task_id"],
            ExperienceDecision(expected_revision=1, decision="useful"))
    claim = await reference_task(store, memories, profile["id"], "inflight")
    await store.decide_experience(profile["id"], item["source_task_id"],
        ExperienceDecision(expected_revision=tested["revision"], decision="retire"))
    await store.finish(profile["id"], claim["id"], claim["lease_token"], output="迟到完成")
    assert (await store.experiences(profile["id"]))[0]["completed"] == 0


async def test_self_cycle_learns_without_manual_task_and_wakes_again(store, memories, clock):
    """Cron 触发的自我演讲可提炼经验；同分钟不重跑，下个整点不重复使用证据。"""
    cron = '0 * * * *'
    profile, _, _ = await setup_learning(store, memories, reflection_cron=cron)
    assert any(task["kind"] == "self_cycle" for task in await store.tasks(profile["id"]))
    ai = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(
        content='{"reflection":"等待新经历","experience":null}',
    )))
    service = AutonomyService(store, memories, ai)
    assert not await service.run_once(profile["id"], reflection_cron=cron)
    clock[0] += timedelta(seconds=3601)
    assert await service.run_once(profile["id"], reflection_cron=cron)
    assert json.loads(ai.complete.await_args.args[0].prompt)["experience_sources"] == []
    assert len(await store.experiences(profile["id"])) == 1


async def test_repeated_method_does_not_reactivate_retired_experience(store, memories):
    """另一任务重复提炼相同方法也不会占新名额或绕过人工停用。"""
    profile, _, item = await setup_learning(store, memories)
    await store.decide_experience(profile["id"], item["source_task_id"],
        ExperienceDecision(expected_revision=1, decision="retire"))
    await store.create_task(profile["id"], TaskCreate(
        request_id="duplicate-source", goal="整理部署资料", steps=(Step(action="draft"),),
    ))
    source = await store.claim(profile["id"])
    await store.finish(profile["id"], source["id"], source["lease_token"], output="已核对资料来源")
    await store.create_task(profile["id"], TaskCreate(
        request_id="duplicate-reflection", goal="反思", steps=(Step(action="reflect"),),
    ))
    claim = await store.claim(profile["id"])
    await store.experience_sources(claim)
    await store.finish(profile["id"], claim["id"], claim["lease_token"], output={
        "reflection": "相同方法", "experience": {
            "source_task_id": source["id"], "applicability": item["applicability"],
            "method": item["method"], "evidence_excerpt": "已核对资料来源",
        },
    })
    saved = await store.experiences(profile["id"])
    assert len(saved) == 1 and saved[0]["status"] == "retired"


async def test_learning_disabled_and_namespace_isolated(store, memories):
    """关闭后保留可核对记录但不提供给模型，其他密钥不能读或修改。"""
    profile, _, item = await setup_learning(store, memories)
    changed = Policy.model_validate({**profile["policy"], "experience_learning": False})
    await store.update_profile(profile["id"], ProfileUpdate(
        expected_revision=profile["revision"], policy=changed,
    ))
    assert len(await store.experiences(profile["id"])) == 1
    assert await store.experiences(profile["id"], goal="整理部署资料") == []
    stranger = AutonomyStore(store.params, connect=store.connect, secret="different-secret")
    with pytest.raises(AiError, match="AUTONOMY_NOT_FOUND"):
        await stranger.experiences(profile["id"])
    with pytest.raises(AiError, match="AUTONOMY_NOT_FOUND"):
        await stranger.decide_experience(profile["id"], item["source_task_id"],
            ExperienceDecision(expected_revision=1, decision="useful"))


async def test_forged_evidence_rolls_back_reflection_and_experience(store, memories):
    """即使来源任务真实存在，未提供的证据或虚构原话也不能保存为经验。"""
    profile, source, item = await setup_learning(store, memories)
    task = await store.create_task(profile["id"], TaskCreate(
        request_id="forged", goal="反思", steps=(Step(action="reflect"),),
    ))
    claim = await store.claim(profile["id"])
    assert await store.experience_sources(claim) == []
    with pytest.raises(AiError, match="AUTONOMY_UNGROUNDED_MEMORY"):
        await store.finish(profile["id"], task["id"], claim["lease_token"], output={
            "reflection": "伪造", "experience": {
                key: item[key] for key in ("source_task_id", "applicability", "method",
                                          "caution", "evidence_excerpt")
            },
        })
    assert (await store.get_profile(profile["id"]))["state"]["latest_reflection"] != "伪造"
    assert len(await store.experiences(profile["id"])) == 1
    assert source["id"] == item["source_task_id"]


async def test_trimmed_experience_does_not_count_as_reference(store, memories):
    """上下文预算移除的经验不登记引用，随后完成也不能伪增使用次数。"""
    profile, _, _ = await setup_learning(store, memories)
    await store.create_task(profile["id"], TaskCreate(
        request_id="long", goal="整理部署资料", steps=(Step(action="draft"),),
    ))
    claim = await store.claim(profile["id"])
    ai = SimpleNamespace(complete=AsyncMock(return_value=SimpleNamespace(content="完成")))
    service = AutonomyService(store, memories, ai)
    await service._model(claim, "整理资料", {"goal": claim["goal"], "previous": "资" * 7500})
    assert json.loads(ai.complete.await_args.args[0].prompt)["task_experiences"] == []
    await store.finish(profile["id"], claim["id"], claim["lease_token"], output="完成")
    assert (await store.experiences(profile["id"]))[0]["completed"] == 0


async def test_cancelled_or_expired_lease_cannot_register_reference(store, memories, clock):
    """模型前的引用检查服从租约，超时不能新增统计依据。"""
    profile, _, item = await setup_learning(store, memories)
    task = await store.create_task(profile["id"], TaskCreate(
        request_id="expired", goal="整理部署资料", steps=(Step(action="draft"),),
    ))
    claim = await store.claim(profile["id"])
    clock[0] += timedelta(seconds=181)
    with pytest.raises(AiError, match="AUTONOMY_CONFLICT"):
        await store.record_experience_use(claim, [item])
    saved = next(row for row in await store.tasks(profile["id"]) if row["id"] == task["id"])
    assert not saved.get("experience_refs")


async def test_no_lesson_consumes_source_and_fabricated_excerpt_is_rejected(store, memories):
    """无经验的任务不会反复复盘；虚构片段会回滚来源消费，允许后续纠正。"""
    profile, _, _ = await setup_learning(store, memories)
    await store.create_task(profile["id"], TaskCreate(
        request_id="another", goal="普通问答", steps=(Step(action="draft"),),
    ))
    source = await store.claim(profile["id"])
    await store.finish(profile["id"], source["id"], source["lease_token"], output="普通回复")
    await store.create_task(profile["id"], TaskCreate(
        request_id="review-again", goal="反思", steps=(Step(action="reflect"),),
    ))
    claim = await store.claim(profile["id"])
    sources = await store.experience_sources(claim)
    assert [item["task_id"] for item in sources] == [source["id"]]
    with pytest.raises(AiError, match="AUTONOMY_UNGROUNDED_MEMORY"):
        await store.finish(profile["id"], claim["id"], claim["lease_token"], output={
            "reflection": "没有依据", "experience": {
                "source_task_id": source["id"], "applicability": "问答",
                "method": ["虚构方法"], "evidence_excerpt": "不存在的证据",
            },
        })
    assert await store.experience_sources(claim) == sources
    assert await store.finish(profile["id"], claim["id"], claim["lease_token"], output={
        "reflection": "没有值得保留的方法", "experience": None,
    })
    await store.create_task(profile["id"], TaskCreate(
        request_id="review-final", goal="反思", steps=(Step(action="reflect"),),
    ))
    assert await store.experience_sources(await store.claim(profile["id"])) == []


async def test_expired_source_experience_is_hidden(store, memories, clock):
    """关联情节到期后，已学经验立即从展示与后续模型检索中移除。"""
    profile, source, _ = await setup_learning(store, memories)
    episode = await store.ingest(profile["id"], EpisodeCreate(
        event_id="bound-source", text="资料来源", occurred_at=clock[0],
    ))

    def bind(connection):
        """模拟事件发现生成的任务关系，保留其余已结束任务状态。"""
        row = store._task(connection, profile["id"], source["id"])
        row["document"]["episode_id"] = episode["id"]
        store._save_task(connection, row)

    await store.run(bind, write=True)
    assert await store.experiences(profile["id"])
    clock[0] += timedelta(days=91)
    assert not await store.experiences(profile["id"])
    assert not await store.experiences(profile["id"], goal="整理部署资料")
