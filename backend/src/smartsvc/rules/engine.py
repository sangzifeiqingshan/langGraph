"""售后规则引擎（确定性，不含任何 LLM 调用）。

对应 01 §8.1 BR-AS-001~013、§8.3 BR-AP-001/002、§8.4 BR-TX。
所有判定返回结构化结果，金额由 RefundCalculator 计算，本模块只做"能不能退"。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from smartsvc.constants import (
    ACTIVE_AFTERSALES_STATUS,
    AS_TYPES,
    DEFAULT_RULE_PARAMS,
    NO_REASON_RETURN_EXCLUDED_CATEGORIES,
    ORDER_ACTIVE_FOR_AFTERSALES,
    RC_NOT_RECEIVED,
    RESULT_MANUAL,
    RESULT_PASS,
    RESULT_REJECT,
    TIER_1,
    TIER_2,
)
from smartsvc.domain.refund.calculator import (
    RefundableItem,
    RefundComputation,
    RefundRequest,
    compute,
)

# ---------------- 原因码（规则维度） ----------------
R_AS_001 = "R-AS-001"  # 无理由退货超 7 天
R_AS_002 = "R-AS-002"  # 质量问题超 15 天
R_AS_003 = "R-AS-003"  # 维修超保修期
R_AS_004 = "R-AS-004"  # 类目不支持无理由
R_AS_005 = "R-AS-005"  # 订单状态不允许售后
R_AS_006 = "R-AS-006"  # 在途仅允许仅退款，且需拦截
R_AS_007 = "R-AS-007"  # 同范围已有活动售后单
R_AS_008 = "R-AS-008"  # 已退满
R_AS_009 = "R-AS-009"  # 按明细申请且不得超行实付
R_AS_010 = "R-AS-010"  # 整单与明细互斥
R_AS_012 = "R-AS-012"  # 需人工核对后才可重新申请
R_AS_013 = "R-AS-013"  # 存在活动单，直接回显
R_AS_014 = "R-AS-014"  # 未收到货但订单已签收，矛盾
R_TYPE = "R-AS-TYPE"   # 类型不合法


@dataclass(frozen=True)
class RuleParams:
    auto_threshold: Decimal = DEFAULT_RULE_PARAMS["refund.auto_threshold"]      # type: ignore[assignment]
    tier2_threshold: Decimal = DEFAULT_RULE_PARAMS["refund.tier2_threshold"]    # type: ignore[assignment]
    risk_manual_threshold: Decimal = DEFAULT_RULE_PARAMS["risk.manual_threshold"]  # type: ignore[assignment]
    return_window_hours: int = DEFAULT_RULE_PARAMS["aftersales.return_window_hours"]        # type: ignore[assignment]
    quality_window_hours: int = DEFAULT_RULE_PARAMS["aftersales.quality_window_hours"]      # type: ignore[assignment]
    repair_window_hours: int = DEFAULT_RULE_PARAMS["aftersales.repair_window_hours"]        # type: ignore[assignment]


@dataclass(frozen=True)
class OrderFacts:
    order_id: int
    order_no: str
    status: str
    version: int
    paid_amount: Decimal
    shipped_at: datetime | None
    delivered_at: datetime | None


@dataclass(frozen=True)
class RiskFacts:
    refund_count_30d: int = 0
    account_age_days: int = 365
    address_change_count_90d: int = 0


@dataclass(frozen=True)
class RuleContext:
    order: OrderFacts
    items: Sequence[RefundableItem]
    request: RefundRequest
    as_type: str
    scope: str                      # order | item
    has_active_same_scope: bool = False
    has_active_any_scope: bool = False
    existing_request_no: str | None = None
    risk: RiskFacts = RiskFacts()
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    params: RuleParams = RuleParams()


@dataclass
class Evaluation:
    result: str                       # pass / reject / manual
    reason_codes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    risk_score: Decimal = Decimal("0.000")
    tier: int = 0
    computation: RefundComputation | None = None
    intercepted: bool = False         # 是否需要先做物流拦截

    @property
    def passed(self) -> bool:
        return self.result in (RESULT_PASS, RESULT_MANUAL)


def _hours_since(ts: datetime | None, now: datetime) -> float | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return (now - ts).total_seconds() / 3600.0


def score_risk(risk: RiskFacts, amount: Decimal) -> Decimal:
    """确定性风险打分（BR-AP-001），0~1，保留三位小数。"""
    s = Decimal("0")
    s += min(Decimal(risk.refund_count_30d) * Decimal("0.12"), Decimal("0.36"))
    if risk.account_age_days < 30:
        s += Decimal("0.20")
    elif risk.account_age_days < 180:
        s += Decimal("0.10")
    s += min(Decimal(risk.address_change_count_90d) * Decimal("0.08"), Decimal("0.16"))
    if amount >= Decimal("3000"):
        s += Decimal("0.10")
    return min(s, Decimal("1")).quantize(Decimal("0.001"))


def route_tier(amount: Decimal, risk_score: Decimal, p: RuleParams) -> int:
    """BR-AP-002 审批路由（唯一口径）。"""
    if risk_score >= p.risk_manual_threshold:
        return TIER_2 if amount > p.tier2_threshold else TIER_1
    if amount <= p.auto_threshold:
        return 0
    if amount <= p.tier2_threshold:
        return TIER_1
    return TIER_2


def evaluate(ctx: RuleContext) -> Evaluation:
    ev = Evaluation(result=RESULT_PASS)
    p = ctx.params
    req = ctx.request

    # ---- 0. 基础合法性 ----
    if ctx.as_type not in AS_TYPES:
        return Evaluation(RESULT_REJECT, [R_TYPE], ["售后类型不合法"])

    # ---- 1. 订单状态（BR-AS-005）----
    if ctx.order.status not in ORDER_ACTIVE_FOR_AFTERSALES:
        return Evaluation(RESULT_REJECT, [R_AS_005], [f"订单状态 {ctx.order.status} 不允许售后"])

    # ---- 2. 申请范围互斥（BR-AS-007 / BR-AS-010）----
    if ctx.has_active_same_scope:
        return Evaluation(
            RESULT_REJECT, [R_AS_007, R_AS_013],
            [f"同范围已有进行中的售后单 {ctx.existing_request_no or ''}".strip()],
        )
    if ctx.scope == "order" and ctx.has_active_any_scope:
        return Evaluation(RESULT_REJECT, [R_AS_010], ["该订单已有进行中的明细售后，不可发起整单售后"])
    if ctx.scope == "item" and ctx.has_active_any_scope:
        return Evaluation(RESULT_REJECT, [R_AS_010], ["该订单已有进行中的整单售后，不可发起明细售后"])

    # ---- 3. 时效（BR-AS-001/002/003）----
    now = ctx.now
    delivered = ctx.order.delivered_at
    is_unreceived = req.reason_code == RC_NOT_RECEIVED

    if is_unreceived and delivered is not None:
        # 声称未收到但系统显示已签收 → 需人工核实
        ev.result = RESULT_MANUAL
        ev.reason_codes.append(R_AS_014)
        ev.notes.append("用户声明未收到货，但订单已签收，需人工核实")
    elif delivered is None:
        # 在途：仅允许仅退款 + 必须拦截（BR-AS-006）
        if ctx.as_type != "refund_only":
            return Evaluation(RESULT_REJECT, [R_AS_006], ["订单在途未签收，仅支持仅退款"])
        ev.intercepted = True
        ev.reason_codes.append(R_AS_006)
        ev.notes.append("订单在途，退款前需完成物流拦截")
    else:
        hours = _hours_since(delivered, now) or 0
        # D-25 修复：先按售后类型分流（repair 走 1 年保修），再按 reason 分流；
        # 原实现 `reason_is_no_reason or not is_quality_issue` 会把
        # repair 且 is_quality_issue=False 的单据错误地按 7 天无理由判定
        if ctx.as_type == "repair":
            if hours > p.repair_window_hours:
                return Evaluation(RESULT_REJECT, [R_AS_003], ["超过 1 年保修期"])
        elif req.reason_is_no_reason or not req.is_quality_issue:
            if hours > p.return_window_hours:
                return Evaluation(RESULT_REJECT, [R_AS_001], [f"已签收 {hours:.1f}h，超过 7 天无理由退货期"])
        else:
            if hours > p.quality_window_hours:
                return Evaluation(RESULT_REJECT, [R_AS_002], [f"已签收 {hours:.1f}h，超过 15 天质量问题退货期"])

    # ---- 4. 类目（BR-AS-004，由 calculator 复检，这里提前给出原因码）----
    if req.reason_is_no_reason:
        bad = {it.category for it in ctx.items if it.category in NO_REASON_RETURN_EXCLUDED_CATEGORIES}
        if bad:
            return Evaluation(RESULT_REJECT, [R_AS_004], [f"类目不支持无理由退货: {sorted(bad)}"])

    # ---- 5. 金额（BR-RF）----
    comp = compute(ctx.items, req)
    if not comp.ok:
        return Evaluation(RESULT_REJECT, [comp.reject_code or R_AS_009], [comp.note or "金额不可退"])
    ev.computation = comp
    if comp.total <= Decimal("0"):
        ev.result = RESULT_MANUAL
        ev.reason_codes.append("AMOUNT_ZERO")
        ev.notes.append("可退金额为 0，按 0 元结案需人工确认")

    # ---- 6. 风险与审批路由（BR-AP-001/002）----
    ev.risk_score = score_risk(ctx.risk, comp.total)
    ev.tier = route_tier(comp.total, ev.risk_score, p)
    if ev.result == RESULT_PASS and ev.tier > 0:
        ev.result = RESULT_MANUAL
        ev.notes.append(f"金额 {comp.total} / 风险 {ev.risk_score} → 需 {ev.tier} 级审批")
    if ev.risk_score >= p.risk_manual_threshold and ev.result == RESULT_PASS:
        ev.result = RESULT_MANUAL
        ev.notes.append("风险分超阈值，强制人工")

    return ev


def needs_intercept(ctx: RuleContext) -> bool:
    """BR-AS-006：在途未签收的退款需先拦截物流。"""
    return ctx.order.delivered_at is None and ctx.order.status == "shipped"


def can_be_cancelled(status: str) -> bool:
    from smartsvc.constants import AS_APPROVED, AS_PENDING_REVIEW, AS_WAITING_RETURN
    return status in (AS_PENDING_REVIEW, AS_APPROVED, AS_WAITING_RETURN)


def active_of(statuses: Sequence[str]) -> bool:
    return any(s in ACTIVE_AFTERSALES_STATUS for s in statuses)


def within(ts: datetime | None, hours: int, now: datetime) -> bool:
    if ts is None:
        return False
    return (_hours_since(ts, now) or 1e9) <= hours


__all__ = [
    "RuleParams", "OrderFacts", "RiskFacts", "RuleContext", "Evaluation",
    "evaluate", "score_risk", "route_tier", "needs_intercept", "can_be_cancelled",
    "R_AS_001", "R_AS_002", "R_AS_003", "R_AS_004", "R_AS_005", "R_AS_006",
    "R_AS_007", "R_AS_008", "R_AS_009", "R_AS_010", "R_AS_012", "R_AS_013", "R_AS_014",
]
