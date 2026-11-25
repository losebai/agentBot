"""对本地话题判定晋级资格，实际写入由各目标的准入规则决定。"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PromotionSignalKind = Literal["preference", "agreement", "fact", "task"]


@dataclass(frozen=True, slots=True)
class SelfReportSignal:
    """宿主已核对本人自述和原文后提供的候选信号。"""

    kind: PromotionSignalKind
    source_event_id: str


@dataclass(frozen=True, slots=True)
class PromotionDecision:
    """记录满足的规则和用于本次判定的实际事件。"""

    reason: Literal["message_count", "self_report"]
    source_event_ids: tuple[str, ...]


class PromotionPolicy(BaseModel):
    """校验策略选择与参数，只有宿主绑定到同一话题的事件才能参与判定。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy: Literal["message_count", "message_count_or_self_report"]
    min_messages: int = Field(default=3, ge=1, le=1000, strict=True)
    early_signals: tuple[PromotionSignalKind, ...] = ("preference", "agreement")

    def evaluate(
        self,
        buffer_type: Literal["topic", "message", "ttl"],
        source_event_ids: tuple[str, ...],
        *,
        self_report: SelfReportSignal | None = None,
    ) -> PromotionDecision | None:
        """只评估话题；同一事件的重放不增加支持，外部引用不能当作自述。"""
        if buffer_type != "topic":
            return None
        if any(not source.strip() for source in source_event_ids):
            raise ValueError("记忆晋级需要有效的来源事件 ID")
        events = tuple(dict.fromkeys(source_event_ids))
        if self_report is not None and self_report.source_event_id not in events:
            raise ValueError("提前晋级的自述必须来自当前话题")
        return _STRATEGIES[self.strategy](self, events, self_report)


def _by_count(
    policy: PromotionPolicy, events: tuple[str, ...], _signal: SelfReportSignal | None,
) -> PromotionDecision | None:
    """达到独立消息门槛即可送审。"""
    if len(events) >= policy.min_messages:
        return PromotionDecision("message_count", events[:policy.min_messages])
    return None


def _by_count_or_self_report(
    policy: PromotionPolicy, events: tuple[str, ...], signal: SelfReportSignal | None,
) -> PromotionDecision | None:
    """允许配置中的真实自述信号提前送审。"""
    decision = _by_count(policy, events, signal)
    if decision is not None:
        return decision
    if signal is not None and signal.kind in policy.early_signals:
        return PromotionDecision("self_report", (signal.source_event_id,))
    return None


_STRATEGIES = {
    "message_count": _by_count,
    "message_count_or_self_report": _by_count_or_self_report,
}

DEFAULT_PROMOTION_POLICY = PromotionPolicy(strategy="message_count")
