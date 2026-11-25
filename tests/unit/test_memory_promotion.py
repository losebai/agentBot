"""验证晋级参数、独立消息计数和临时资料边界。"""

import pytest
from pydantic import ValidationError

from agent_bot.memory.promotion import PromotionDecision, PromotionPolicy, SelfReportSignal


def test_message_count_uses_configured_number_of_distinct_sources() -> None:
    """改变阈值后，重复投递和有来源的自述都不能绕过纯条数策略。"""
    policy = PromotionPolicy(strategy="message_count", min_messages=2)
    signal = SelfReportSignal("preference", "one")
    assert policy.evaluate("topic", ("one", "one"), self_report=signal) is None
    assert policy.evaluate("topic", ("one", "one", "two")) == PromotionDecision(
        "message_count", ("one", "two"),
    )


def test_self_report_strategy_respects_allowed_signals_and_source_membership() -> None:
    """只有配置允许且在本话题存在证据的信号能提前晋级。"""
    policy = PromotionPolicy(strategy="message_count_or_self_report", early_signals=("agreement",))
    preference = SelfReportSignal("preference", "one")
    agreement = SelfReportSignal("agreement", "one")
    assert policy.evaluate("topic", ("one",), self_report=preference) is None
    assert policy.evaluate("topic", ("one",), self_report=agreement) == PromotionDecision(
        "self_report", ("one",),
    )
    assert policy.evaluate("topic", ("one", "two", "three"), self_report=preference) == (
        PromotionDecision("message_count", ("one", "two", "three"))
    )
    with pytest.raises(ValueError, match="必须来自当前话题"):
        policy.evaluate("topic", ("one",), self_report=SelfReportSignal("agreement", "other"))


def test_ttl_never_enters_promotion() -> None:
    """即使条数和自述两个门槛均满足，实时记录也不晋级。"""
    policy = PromotionPolicy(strategy="message_count_or_self_report", min_messages=1)
    signal = SelfReportSignal("preference", "one")
    assert policy.evaluate("ttl", ("one",), self_report=signal) is None


@pytest.mark.parametrize("settings", [{"strategy": "missing"}, {"min_messages": 0}])
def test_invalid_policy_is_rejected(settings: dict[str, object]) -> None:
    """非法策略或阈值不能静默换成默认规则。"""
    with pytest.raises(ValidationError):
        PromotionPolicy.model_validate({"strategy": "message_count", **settings})
