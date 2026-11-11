"""退款金额计算（BR-RF-001 ~ BR-RF-007）。

硬约束（01 §8.6 红线）：
- 只允许本模块计算金额，任何节点/LLM 都不得产出金额；
- 只用 Decimal，禁止 float；
- 结果 ≤ 0 时不得产生负金额，按责任方分别处理。
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from smartsvc.constants import (
    NO_REASON_RETURN_EXCLUDED_CATEGORIES,
    RC_NO_REASON,
    RC_QUALITY,
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

Responsibility = Literal["merchant", "buyer"]
Scope = Literal["order", "item"]

# 原因码 → 拒绝码
REJECT_AMOUNT_NOT_REFUNDABLE = "AMOUNT_NOT_REFUNDABLE"
REJECT_EXCEEDS_REMAINING = "AMOUNT_EXCEEDS_REMAINING"
REJECT_QUANTITY_INVALID = "QUANTITY_INVALID"


def q2(v: Decimal) -> Decimal:
    """统一舍入：两位小数，ROUND_HALF_UP（BR-RF-006）。"""
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RefundableItem:
    order_item_id: int
    quantity: int              # 该行原始数量
    item_paid_amount: Decimal  # 分摊优惠后的实付（含运费分摊）
    shipping_share: Decimal    # 该行分摊的运费
    refunded_amount: Decimal   # 已退金额
    category: str
    item_version: int = 1


@dataclass(frozen=True)
class RefundRequest:
    scope: Scope
    responsibility: Responsibility
    is_quality_issue: bool
    shipping_insurance: bool = False
    quantity: int = 0                       # scope=item 时必填
    order_item_id: int | None = None        # scope=item 时必填
    reason_code: str = RC_QUALITY

    @property
    def reason_is_no_reason(self) -> bool:
        return self.reason_code == RC_NO_REASON


@dataclass(frozen=True)
class RefundLine:
    order_item_id: int
    quantity: int
    goods_amount: Decimal
    shipping_amount: Decimal
    amount: Decimal
    item_version: int
    refunded_at_decision: Decimal


@dataclass
class RefundComputation:
    ok: bool
    total: Decimal
    lines: list[RefundLine] = field(default_factory=list)
    reject_code: str | None = None
    note: str | None = None

    @property
    def amount_breakdown(self) -> dict:
        return {
            "total": str(self.total),
            "lines": [
                {
                    "order_item_id": ln.order_item_id,
                    "quantity": ln.quantity,
                    "goods_amount": str(ln.goods_amount),
                    "shipping_amount": str(ln.shipping_amount),
                    "amount": str(ln.amount),
                    "item_version": ln.item_version,
                    "refunded_at_decision": str(ln.refunded_at_decision),
                }
                for ln in self.lines
            ],
        }


def _check_scope(items: list[RefundableItem], req: RefundRequest) -> RefundableItem | None:
    if req.scope == "item":
        if req.order_item_id is None or req.quantity <= 0:
            return None
        for it in items:
            if it.order_item_id == req.order_item_id:
                return it
    return None


def compute(items: Iterable[RefundableItem], req: RefundRequest) -> RefundComputation:
    """计算退款金额。返回 ok=False 时 total 必为 0，且带 reject_code。"""
    items = list(items)
    if not items:
        return RefundComputation(False, ZERO, reject_code=REJECT_AMOUNT_NOT_REFUNDABLE, note="无可用明细")

    # ---- 1. 无理由退货的类目限制（BR-AS-004）----
    if req.reason_is_no_reason:
        blocked = [it for it in items if it.category in NO_REASON_RETURN_EXCLUDED_CATEGORIES]
        if blocked:
            return RefundComputation(
                False, ZERO, reject_code="CATEGORY_NO_REASON_EXCLUDED",
                note=f"类目不支持无理由退货: {sorted({b.category for b in blocked})}",
            )

    # ---- 2. 选行 / 校验数量 ----
    if req.scope == "item":
        target = _check_scope(items, req)
        if target is None:
            return RefundComputation(False, ZERO, reject_code=REJECT_QUANTITY_INVALID, note="明细不存在")
        if req.quantity > target.quantity:
            return RefundComputation(False, ZERO, reject_code=REJECT_QUANTITY_INVALID, note="数量超出该行数量")
        selected = [(target, req.quantity)]
    else:
        selected = [(it, it.quantity) for it in items]

    # ---- 3. 逐行计算 ----
    lines: list[RefundLine] = []
    for it, qty in selected:
        remaining = q2(it.item_paid_amount - it.refunded_amount)
        if remaining <= ZERO:
            continue

        # 商品部分 = 实付 − 运费分摊（运费单独判定是否退）
        goods_share = q2(it.item_paid_amount - it.shipping_share)
        if qty == it.quantity:
            goods = goods_share
            shipping_base = it.shipping_share
        else:
            # 按数量比例分摊，尾差随最后一行吸收（本函数逐行独立，故四舍五入后截断到剩余额度）
            ratio = Decimal(qty) / Decimal(it.quantity)
            goods = q2(goods_share * ratio)
            shipping_base = q2(it.shipping_share * ratio)

        # 运费归属（BR-RF-003）
        if req.responsibility == "merchant":
            shipping = shipping_base
        elif req.shipping_insurance:
            shipping = ZERO          # 运费险已理赔，不重复退
        else:
            shipping = ZERO

        amount = q2(goods + shipping)
        amount = min(amount, remaining)          # 不得超过剩余可退（BR-AS-008/009）
        if amount <= ZERO:
            continue
        lines.append(RefundLine(
            order_item_id=it.order_item_id,
            quantity=qty,
            goods_amount=goods,
            shipping_amount=shipping,
            amount=amount,
            item_version=it.item_version,
            refunded_at_decision=q2(it.refunded_amount),
        ))

    total = q2(sum((ln.amount for ln in lines), ZERO))

    # ---- 4. BR-RF-007：≤ 0 的处理 ----
    if total <= ZERO or not lines:
        if req.responsibility == "merchant":
            return RefundComputation(True, ZERO, lines=[], note="无剩余可退金额，按 0 元结案")
        return RefundComputation(
            False, ZERO, reject_code=REJECT_AMOUNT_NOT_REFUNDABLE,
            note="可退金额为 0（优惠已抵扣完且运费由买家承担）",
        )

    return RefundComputation(True, total, lines=lines)


def refundable_of(items: Iterable[RefundableItem]) -> Decimal:
    """当前剩余可退总额（用于超额校验与前端展示）。"""
    return q2(sum((max(ZERO, it.item_paid_amount - it.refunded_amount) for it in items), ZERO))
