"""保存改善提案和审查回执，不启动任务或解释提案内容。"""

import logging
import os
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

logger = logging.getLogger(__name__)
ProposalSource = Literal["dsh", "taobot_admin", "taobot_agent"]
ProposalStatus = Literal["pending_review", "accepted", "rejected"]
VerificationStatus = Literal["passed", "failed", "unknown"]
_LIMIT = 20
_MAX_FILE_BYTES = 512 * 1024


class ProposalStorageError(RuntimeError):
    """独立提案存储不可用；不得把未落盘的操作报告为成功。"""


class ProposalInput(BaseModel):
    """提案只有纯文本问题描述，没有工作区、命令、补丁或审批字段。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(min_length=1, max_length=500)


class ProposalDecisionInput(BaseModel):
    """管理员只能改变审查状态，不能通过该接口提交补丁或执行指令。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["accept", "reject"]
    note: str | None = Field(default=None, max_length=500)


class VerificationInput(BaseModel):
    """记录 DSH 客户端自报的验证摘要，不证明实际执行或沙箱状态。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
    status: VerificationStatus
    summary: str = Field(min_length=1, max_length=1000)
    tests: str | None = Field(default=None, max_length=1000)


class Proposal(BaseModel):
    """服务端分配编号；接受提案仍不等于执行或部署。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    created_at: AwareDatetime
    summary: str = Field(min_length=1, max_length=500)
    source: ProposalSource
    status: ProposalStatus = "pending_review"
    decided_at: AwareDatetime | None = None
    decision_note: str | None = Field(default=None, max_length=500)
    verification: VerificationInput | None = None
    verified_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_state(self) -> "Proposal":
        """不从损坏快照恢复缺少审查凭据的状态。"""
        pending = self.status == "pending_review"
        if pending != (self.decided_at is None) or (pending and self.decision_note is not None):
            raise ValueError("invalid proposal decision state")
        if ((self.verification is None) != (self.verified_at is None)
                or (self.verification is not None and self.status != "accepted")):
            raise ValueError("invalid proposal verification state")
        return self


class _Snapshot(BaseModel):
    """版本化的本地文件，保持收件箱最新记录在前。"""

    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    items: tuple[Proposal, ...] = Field(max_length=_LIMIT)

    @model_validator(mode="after")
    def validate_unique(self) -> "_Snapshot":
        """拒绝重复编号，避免处置与报告指向不同记录。"""
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("duplicate proposal id")
        return self


class ProposalInbox:
    """每个 taobot 进程独立持有；可将最近提案原子保存到专用文件。"""

    def __init__(self, path: Path | None = None) -> None:
        """启动时只读取配置指定的快照；损坏时拒绝覆盖。"""
        self._path = path
        self._lock = Lock()
        self._recent = self._load(path) if path is not None else ()

    @staticmethod
    def _load(path: Path) -> tuple[Proposal, ...]:
        """缺失文件代表首次启动，错误或超大快照不当作空收件箱。"""
        try:
            with path.open("rb") as file:
                data = file.read(_MAX_FILE_BYTES + 1)
            if len(data) > _MAX_FILE_BYTES:
                raise ProposalStorageError("DSH proposal snapshot is too large")
            return _Snapshot.model_validate_json(data).items
        except FileNotFoundError:
            return ()
        except (OSError, ValidationError) as error:
            raise ProposalStorageError("DSH proposal snapshot cannot be loaded") from error

    def _commit(self, items: tuple[Proposal, ...]) -> None:
        """持锁刷盘并原子替换，成功后才发布新内存状态。"""
        path = self._path
        if path is not None:
            temporary = None
            try:
                data = _Snapshot(version=1, items=items).model_dump_json().encode()
                path.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=path.parent, delete=False) as file:
                    temporary = Path(file.name)
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                temporary.replace(path)
            except (OSError, ValueError) as error:
                raise ProposalStorageError("DSH proposal snapshot cannot be saved") from error
            finally:
                if temporary is not None:
                    with suppress(OSError):
                        temporary.unlink(missing_ok=True)
        self._recent = items

    def submit(self, proposal: ProposalInput, *, source: ProposalSource) -> Proposal:
        """登记描述和已认证来源，不解析内容或触发外部调用。"""
        record = Proposal(
            id=uuid4().hex, created_at=datetime.now(timezone.utc),
            summary=proposal.summary, source=source,
        )
        with self._lock:
            self._commit((record, *self._recent[:_LIMIT - 1]))
        logger.info("DSH proposal received id=%s source=%s", record.id, source)
        return record

    def decide(self, proposal_id: str, decision: ProposalDecisionInput) -> Proposal | None:
        """只处置仍待审查的提案，不启动 DSH 或执行命令。"""
        with self._lock:
            for index, item in enumerate(self._recent):
                if item.id != proposal_id or item.status != "pending_review":
                    continue
                updated = item.model_copy(update={
                    "status": "accepted" if decision.decision == "accept" else "rejected",
                    "decided_at": datetime.now(timezone.utc),
                    "decision_note": decision.note,
                })
                self._commit((*self._recent[:index], updated, *self._recent[index + 1:]))
                return updated
        return None

    def record_verification(self, proposal_id: str, result: VerificationInput) -> Proposal | None:
        """只接收已接受提案的首份外部报告，未知结果不当作通过。"""
        with self._lock:
            for index, item in enumerate(self._recent):
                if item.id != proposal_id or item.status != "accepted" or item.verification:
                    continue
                updated = item.model_copy(update={
                    "verification": result, "verified_at": datetime.now(timezone.utc),
                })
                self._commit((*self._recent[:index], updated, *self._recent[index + 1:]))
                return updated
        return None

    def list(self) -> tuple[Proposal, ...]:
        """返回最近已提交的只读快照，读取不等待磁盘写入。"""
        return self._recent
