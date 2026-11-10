"""任务经验保存在身份文档内；来源、引用及效果与任务提交共享事务，不新增事实记忆。"""

import json
import re
from typing import Any

from agent_bot.ai.database import query
from agent_bot.ai.errors import AiError
from agent_bot.autonomy.contracts import ExperienceDecision, ExperienceProposal
from agent_bot.memory.policy import normalized_content, time_value


def terms(text: str) -> set[str]:
    """中文按双字片段、英文按单词匹配，避免无关经验仅因最近创建被注入。"""
    words = set(re.findall(r"[a-z0-9_]{2,}", text.casefold()))
    for segment in re.findall(r"[\u4e00-\u9fff]+", text):
        words.update(segment[index:index + 2] for index in range(len(segment) - 1))
    return words


class ExperienceMixin:
    """复用身份锁、任务租约与命名空间；最多保留32条经验且不自动覆盖人工停用记录。"""

    def _experience_source(self, connection: Any, row: dict) -> dict | None:
        """仅真实结束的文字任务能提供经验，关联情节过期或遗忘后停止使用。"""
        doc = row["document"]
        if row["status"] not in {"succeeded", "failed"} or not any(
            step["action"] == "draft" for step in doc["steps"]
        ):
            return None
        if doc.get("episode_id"):
            episode = query(connection,
                "SELECT document_json,expires_at FROM agent_bot_autonomy_episode "
                "WHERE id=%s AND profile_id=%s", (doc["episode_id"], row["profile_id"]), one=True)
            if (not episode or time_value(episode["expires_at"]) <= self.now()
                    or json.loads(episode["document_json"]).get("forgotten")):
                return None
        evidence = (doc.get("error_code") if row["status"] == "failed" else
                    next((output for output in reversed(doc["outputs"])
                          if isinstance(output, str)), ""))
        if not evidence:
            return None
        return {"task_id": row["id"], "goal": doc["goal"][:200],
                "status": row["status"], "evidence": evidence[:600],
                "attempted_steps": [
                    {"action": step["action"], "text": step["text"][:120]}
                    for step in doc["steps"][:min(doc["cursor"] + 1, 8)]
                ]}

    def _live_experiences(self, connection: Any, profile: dict) -> list[dict]:
        """所有读取重新核对任务来源；过期记录不再进入模型或管理列表。"""
        return [item for item in profile["document"].get("experiences", [])
                if self._experience_source(connection, self._task(
                    connection, profile["id"], item["source_task_id"]))]

    def _experience_lease(self, connection: Any, claim: dict) -> tuple[dict, dict]:
        """在模型请求前核对学习开关及当前执行权，暂停或取消不能留下新的引用。"""
        profile = self._profile(connection, claim["profile_id"], lock=True)
        row = self._task(connection, claim["profile_id"], claim["id"])
        if (profile["document"]["policy"]["paused"]
                or not profile["document"]["policy"].get("experience_learning")
                or row["status"] != "running" or row["lease_token"] != claim["lease_token"]
                or time_value(row["lease_expires_at"]) <= self.now()):
            raise AiError("AUTONOMY_CONFLICT", status_code=409)
        return profile, row

    async def experience_sources(self, claim: dict) -> list[dict]:
        """每轮反思固定一份尚未复盘的证据，模型不得引用未提供的任务。"""
        def write(connection: Any) -> list[dict]:
            """来源快照与租约一起保留，结果提交时再次核对有效性。"""
            profile, task = self._experience_lease(connection, claim)
            existing = profile["document"].get("experiences", [])
            sources = []
            if len(existing) < 32:
                known = {item["source_task_id"] for item in existing}
                rows = query(connection,
                    "SELECT * FROM agent_bot_autonomy_task WHERE profile_id=%s "
                    "AND status IN ('succeeded','failed') "
                    "ORDER BY updated_at DESC,id DESC LIMIT 50",
                    (profile["id"],))
                for row in rows:
                    document = json.loads(row["document_json"])
                    if row["id"] in known or document.get("experience_reviewed"):
                        continue
                    source = self._experience_source(connection, {
                        **row, "document": document,
                    })
                    if source:
                        sources.append(source)
                        break
            task["document"]["experience_sources"] = [item["task_id"] for item in sources]
            self._save_task(connection, task, token=task["lease_token"],
                            expires=task["lease_expires_at"])
            return sources
        return await self.run(write, write=True)

    def _learn_experience(
        self, connection: Any, profile: dict, task: dict, proposal: ExperienceProposal | None,
    ) -> None:
        """反思结果与经验原子保存；逐字证据仅证明来源，不证明方法有效。"""
        if not profile["document"]["policy"].get("experience_learning"):
            return
        # 无值得保留的方法也标记已复盘，避免每次唤醒反复消费同一段经历。
        for source_id in task["document"].get("experience_sources", []):
            source_task = self._task(connection, profile["id"], source_id)
            source_task["document"]["experience_reviewed"] = True
            self._save_task(connection, source_task)
        if proposal is None:
            return
        experiences = profile["document"].setdefault("experiences", [])
        if (proposal.source_task_id not in task["document"].get("experience_sources", [])
                or len(experiences) >= 32):
            raise AiError("AUTONOMY_UNGROUNDED_MEMORY", status_code=422)
        if any(item["source_task_id"] == proposal.source_task_id for item in experiences):
            return
        source = self._experience_source(connection, self._task(
            connection, profile["id"], proposal.source_task_id))
        if source is None or proposal.evidence_excerpt not in source["evidence"]:
            raise AiError("AUTONOMY_UNGROUNDED_MEMORY", status_code=422)
        if any(
            normalized_content(item["applicability"]) == normalized_content(proposal.applicability)
            and [normalized_content(step) for step in item["method"]]
            == [normalized_content(step) for step in proposal.method]
            for item in experiences
        ):
            # 重复方法不占第二个名额，已停用方法也不能借另一来源悄悄恢复。
            return
        item = {**proposal.model_dump(mode="json"), "revision": 1, "status": "candidate",
                "source_status": source["status"], "source_goal": source["goal"],
                "completed": 0, "failed": 0, "consecutive_failures": 0}
        experiences.append(item)
        self._audit(connection, profile["id"], "experience_learned", item, source["task_id"])

    async def experiences(self, id: str, *, goal: str | None = None) -> list[dict]:
        """管理端读取来源与效果，模型端只选最多两条相关且未停用的经验。"""
        def read(connection: Any) -> list[dict]:
            """匹配仅在当前身份内完成，关闭学习后停止向模型提供经验。"""
            profile = self._profile(connection, id)
            rows = self._live_experiences(connection, profile)
            if goal is None:
                return rows
            if not profile["document"]["policy"].get("experience_learning"):
                return []
            wanted = terms(goal)
            ranked = [(len(wanted & terms(item["applicability"])), item)
                      for item in rows if item["status"] != "retired"]
            ranked.sort(key=lambda pair: pair[0], reverse=True)
            return [item for score, item in ranked[:2] if score >= 2]
        return await self.run(read)

    async def record_experience_use(self, claim: dict, references: list[dict]) -> None:
        """只登记实际保留在提示词中的经验版本，重试引用去重且不预先计为有效。"""
        def write(connection: Any) -> None:
            """写入引用时复核状态，停用或修改发生后旧快照不能继续用于新请求。"""
            profile, row = self._experience_lease(connection, claim)
            live = {(item["source_task_id"], item["revision"]) for item in
                    self._live_experiences(connection, profile) if item["status"] != "retired"}
            refs = row["document"].setdefault("experience_refs", [])
            for item in references:
                ref = {"source_task_id": item["source_task_id"], "revision": item["revision"]}
                if (ref["source_task_id"], ref["revision"]) not in live:
                    raise AiError("AUTONOMY_CONFLICT", status_code=409)
                if ref not in refs:
                    refs.append(ref)
            self._save_task(connection, row, token=row["lease_token"],
                            expires=row["lease_expires_at"])
        await self.run(write, write=True)

    def _experience_outcome(self, connection: Any, profile: dict, row: dict) -> None:
        """终态只计一次参考后的执行结果；连续两次失败暂停试用，不宣称因果有效性。"""
        doc = row["document"]
        if (row["status"] not in {"succeeded", "failed"} or doc.get("experience_counted")
                or not doc.get("experience_refs")):
            return
        doc["experience_counted"] = True
        references = {(item["source_task_id"], item["revision"])
                      for item in doc.get("experience_refs", [])}
        for item in profile["document"].get("experiences", []):
            if (item["source_task_id"], item["revision"]) not in references:
                continue
            failed = row["status"] == "failed"
            item["failed" if failed else "completed"] += 1
            item["consecutive_failures"] = item["consecutive_failures"] + 1 if failed else 0
            if item["consecutive_failures"] >= 2 and item["status"] != "retired":
                item["status"] = "retired"
                item["revision"] += 1
            self._audit(connection, profile["id"], "experience_outcome", {
                "source_task_id": item["source_task_id"], "revision": item["revision"],
                "task_status": row["status"], "experience_status": item["status"],
            }, row["id"])

    async def decide_experience(
        self, id: str, source_id: str, decision: ExperienceDecision,
    ) -> dict:
        """人工确认、停用和重新试用都更新版本，旧请求反馈不能覆盖新版本。"""
        def write(connection: Any) -> dict:
            """身份锁下校验所见版本，反馈有审计且不能新增经验或更改来源。"""
            profile = self._profile(connection, id, lock=True)
            item = next((item for item in self._live_experiences(connection, profile)
                         if item["source_task_id"] == source_id), None)
            if item is None:
                raise AiError("AUTONOMY_NOT_FOUND", status_code=404)
            if item["revision"] != decision.expected_revision:
                raise AiError("AUTONOMY_CONFLICT", status_code=409)
            item.update(status={"useful": "confirmed", "retire": "retired",
                                "retest": "candidate"}[decision.decision],
                        revision=item["revision"] + 1, consecutive_failures=0,
                        completed=0, failed=0)
            self._save_profile(connection, profile)
            self._audit(connection, id, "experience_feedback", {
                "decision": decision.decision, "experience": item,
            }, source_id)
            return item
        return await self.run(write, write=True)
