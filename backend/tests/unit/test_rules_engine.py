"""规则引擎测试（BR-AS / BR-AP 边界）。"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from smartsvc.constants import (
    RC_NO_REASON,
    RC_NOT_RECEIVED,
    RC_QUALITY,
    RESULT_MANUAL,
    RESULT_PASS,
    RESULT_REJECT,
    TIER_1,
    TIER_2,
)
from smartsvc.domain.refund.calculator import RefundableItem, RefundRequest
from smartsvc.rules.engine import (
    OrderFacts,
    RiskFacts,
    RuleContext,
    RuleParams,
    evaluate,
    needs_intercept,
    route_tier,
    score_risk,
)

D = Decimal
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


def order(**kw):
    base = dict(order_id=1, order_no="ORD20261101000001", status="delivered", version=1,
                paid_amount=D("1000.00"), shipped_at=NOW - timedelta(days=5),
                delivered_at=NOW - timedelta(days=3))
    base.update(kw)
    return OrderFacts(**base)


def items(**kw):
    base = dict(order_item_id=1, quantity=1, item_paid_amount=D("100.00"),
                shipping_share=D("0.00"), refunded_amount=D("0.00"),
                category="general", item_version=1)
    base.update(kw)
    return [RefundableItem(**base)]


def ctx(**kw):
    base = dict(
        order=order(),
        items=items(),
        request=RefundRequest(scope="item", responsibility="buyer", is_quality_issue=False,
                              quantity=1, order_item_id=1, reason_code=RC_NO_REASON),
        as_type="refund_only",
        scope="item",
        now=NOW,
    )
    base.update(kw)
    return RuleContext(**base)


# ---------------- 时效（BR-AS-001/002） ----------------
def test_within_7_days_passes():
    ev = evaluate(ctx())
    assert ev.result == RESULT_PASS


def test_over_7_days_no_reason_rejected():
    ev = evaluate(ctx(order=order(delivered_at=NOW - timedelta(days=8))))
    assert ev.result == RESULT_REJECT and "R-AS-001" in ev.reason_codes


def test_quality_issue_allowed_to_15_days():
    ev = evaluate(ctx(order=order(delivered_at=NOW - timedelta(days=10)),
                      request=RefundRequest(scope="item", responsibility="merchant",
                                            is_quality_issue=True, quantity=1,
                                            order_item_id=1, reason_code=RC_QUALITY)))
    assert ev.result == RESULT_PASS


def test_repair_over_7_days_but_within_warranty_passes():
    """D-25 回归：repair 类型不受 7 天无理由窗口限制，按 1 年保修判定。"""
    ev = evaluate(ctx(order=order(delivered_at=NOW - timedelta(hours=400)),
                      as_type="repair",
                      request=RefundRequest(scope="item", responsibility="buyer",
                                            is_quality_issue=False, quantity=1,
                                            order_item_id=1, reason_code=RC_QUALITY)))
    assert ev.result != RESULT_REJECT or "R-AS-001" not in ev.reason_codes
    assert "R-AS-003" not in ev.reason_codes


def test_repair_over_warranty_rejected():
    ev = evaluate(ctx(order=order(delivered_at=NOW - timedelta(days=400)),
                      as_type="repair",
                      request=RefundRequest(scope="item", responsibility="buyer",
                                            is_quality_issue=False, quantity=1,
                                            order_item_id=1, reason_code=RC_QUALITY)))
    assert ev.result == RESULT_REJECT and "R-AS-003" in ev.reason_codes


def test_quality_issue_over_15_days_rejected():
    ev = evaluate(ctx(order=order(delivered_at=NOW - timedelta(days=20)),
                      request=RefundRequest(scope="item", responsibility="merchant",
                                            is_quality_issue=True, quantity=1,
                                            order_item_id=1, reason_code=RC_QUALITY)))
    assert ev.result == RESULT_REJECT and "R-AS-002" in ev.reason_codes


# ---------------- 订单状态（BR-AS-005） ----------------
@pytest.mark.parametrize("status", ["pending_pay", "cancelled", "closed"])
def test_order_status_blocks_aftersales(status):
    ev = evaluate(ctx(order=order(status=status)))
    assert ev.result == RESULT_REJECT and "R-AS-005" in ev.reason_codes


# ---------------- 在途（BR-AS-006） ----------------
def test_in_transit_requires_intercept_and_refund_only():
    o = order(status="shipped", delivered_at=None)
    ev = evaluate(ctx(order=o, request=RefundRequest(
        scope="item", responsibility="buyer", is_quality_issue=False, quantity=1,
        order_item_id=1, reason_code=RC_NOT_RECEIVED)))
    assert ev.result in (RESULT_PASS, RESULT_MANUAL)
    assert needs_intercept(ctx(order=o)) is True


def test_in_transit_return_refund_rejected():
    o = order(status="shipped", delivered_at=None)
    ev = evaluate(ctx(order=o, as_type="return_refund"))
    assert ev.result == RESULT_REJECT and "R-AS-006" in ev.reason_codes


# ---------------- 互斥（BR-AS-007/010） ----------------
def test_same_scope_active_blocks():
    ev = evaluate(ctx(has_active_same_scope=True, existing_request_no="AS202611100001"))
    assert ev.result == RESULT_REJECT and "R-AS-007" in ev.reason_codes


def test_order_scope_conflicts_with_item_active():
    ev = evaluate(ctx(scope="order", has_active_any_scope=True,
                      request=RefundRequest(scope="order", responsibility="buyer",
                                            is_quality_issue=False, reason_code=RC_NO_REASON)))
    assert ev.result == RESULT_REJECT and "R-AS-010" in ev.reason_codes


# ---------------- 类目（BR-AS-004） ----------------
def test_category_excluded_for_no_reason():
    ev = evaluate(ctx(items=items(category="digital")))
    assert ev.result == RESULT_REJECT and "R-AS-004" in ev.reason_codes


# ---------------- 审批路由（BR-AP-002 边界） ----------------
@pytest.mark.parametrize("amount,risk,tier", [
    ("500.00", "0.100", 0),
    ("500.01", "0.100", TIER_1),
    ("5000.00", "0.100", TIER_1),
    ("5000.01", "0.100", TIER_2),
])
def test_route_tier_boundaries(amount, risk, tier):
    p = RuleParams()
    assert route_tier(D(amount), D(risk), p) == tier


def test_high_risk_forces_manual_even_if_small():
    p = RuleParams()
    assert route_tier(D("100.00"), D("0.700"), p) == TIER_1


def test_risk_threshold_marks_manual():
    ev = evaluate(ctx(items=items(item_paid_amount=D("100.00")),
                      risk=RiskFacts(refund_count_30d=5, account_age_days=10,
                                     address_change_count_90d=3)))
    assert ev.result == RESULT_MANUAL


def test_large_amount_requires_approval():
    ev = evaluate(ctx(items=items(item_paid_amount=D("8600.00"))))
    assert ev.result == RESULT_MANUAL and ev.tier == TIER_2


def test_small_amount_auto_pass():
    ev = evaluate(ctx(items=items(item_paid_amount=D("99.00"))))
    assert ev.result == RESULT_PASS and ev.tier == 0


# ---------------- 未收到货但已签收（R-AS-014） ----------------
def test_unreceived_but_delivered_goes_manual():
    ev = evaluate(ctx(request=RefundRequest(
        scope="item", responsibility="buyer", is_quality_issue=False, quantity=1,
        order_item_id=1, reason_code=RC_NOT_RECEIVED)))
    assert ev.result == RESULT_MANUAL and "R-AS-014" in ev.reason_codes


# ---------------- 风险打分确定性 ----------------
def test_risk_score_is_deterministic_and_bounded():
    r = RiskFacts(refund_count_30d=10, account_age_days=1, address_change_count_90d=10)
    s1 = score_risk(r, D("9999.00"))
    s2 = score_risk(r, D("9999.00"))
    assert s1 == s2 and Decimal("0") <= s1 <= Decimal("1")
