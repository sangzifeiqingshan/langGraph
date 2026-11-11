"""售后受理服务：加载快照 → 互斥校验 → 规则评估 → 建单/工单 → 路由审批。

对应 03 §7.3（快照契约）、03 §5.5（售后子图）、04 §10.1（事务顺序）、01 BR-AS-010。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from smartsvc.constants import (
    ACTIVE_AFTERSALES_STATUS,
    AS_APPROVED,
    AS_PENDING_REVIEW,
    DEFAULT_RULE_PARAMS,
    ITEM_AS_APPLYING,
    OPERATOR_SYSTEM,
    RESULT_MANUAL,
    RESULT_PASS,
    RESULT_REJECT,
    TICKET_IN_PROGRESS,
    TICKET_WAITING_APPROVAL,
)
from smartsvc.domain.aftersales import state_machine as sm
from smartsvc.domain.approval.service import create_approval
from smartsvc.domain.idempotency.service import build_create_key
from smartsvc.domain.refund.calculator import RefundableItem, RefundRequest
from smartsvc.models import (
    AfterSalesRequest,
    AfterSalesTicket,
    AuditLog,
    Order,
    OrderItem,
    Product,
    ProductSku,
    RuleConfig,
    TicketEvent,
    User,
)
from smartsvc.rules.engine import (
    OrderFacts,
    RuleContext,
    RuleParams,
    evaluate,
    needs_intercept,
)


class AfterSalesError(Exception):
    def __init__(self, code: str, message: str = "", http_status: int = 400):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.http_status = http_status


@dataclass
class CreateResult:
    request_no: str | None
    status: str | None
    result: str                  # pass / reject / manual
    amount: Decimal
    tier: int
    reason_codes: list[str]
    notes: list[str]
    approval_id: int | None = None
    requires_intercept: bool = False
    request_id: int | None = None


def build_request_no() -> str:
    return f"AS{datetime.now(UTC):%Y%m%d}{uuid.uuid4().hex[:6].upper()}"


def build_ticket_no() -> str:
    return f"TK{datetime.now(UTC):%Y%m%d}{uuid.uuid4().hex[:6].upper()}"


async def load_rule_params(s: AsyncSession) -> RuleParams:
    """阈值唯一真相源是 rule_configs 表；缺项回落到代码默认值。"""
    rows = (await s.execute(select(RuleConfig).where(RuleConfig.status == "active"))).scalars().all()
    values = dict(DEFAULT_RULE_PARAMS)
    for r in rows:
        if isinstance(r.params, dict) and "value" in r.params:
            values[r.rule_code] = r.params["value"]
    return RuleParams(
        auto_threshold=Decimal(str(values["refund.auto_threshold"])),
        tier2_threshold=Decimal(str(values["refund.tier2_threshold"])),
        risk_manual_threshold=Decimal(str(values["risk.manual_threshold"])),
        return_window_hours=int(values["aftersales.return_window_hours"]),
        quality_window_hours=int(values["aftersales.quality_window_hours"]),
        repair_window_hours=int(values["aftersales.repair_window_hours"]),
    )


async def load_order_snapshot(s: AsyncSession, *, user_id: int, order_no: str,
                              for_update: bool = False) -> tuple[Order, list[OrderItem]]:
    """订单快照唯一入口（03 §7.3）：确认存在、归属、返回订单与明细。"""
    stmt = select(Order).where(Order.order_no == order_no)
    if for_update and s.bind is not None and s.bind.dialect.name != "sqlite":
        stmt = stmt.with_for_update()
    order = await s.scalar(stmt)
    if order is None:
        raise AfterSalesError("ORDER_NOT_FOUND", "订单不存在", 404)
    if order.user_id != user_id:
        raise AfterSalesError("FORBIDDEN", "无权访问该订单", 403)
    items = list((await s.execute(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id)
    )).scalars().all())
    return order, items


async def _category_map(s: AsyncSession, items: list[OrderItem]) -> dict[int, str]:
    if not items:
        return {}
    skus = (await s.execute(
        select(ProductSku.id, Product.category).join(Product, Product.id == ProductSku.product_id)
        .where(ProductSku.id.in_([i.sku_id for i in items]))
    )).all()
    return {sku_id: cat for sku_id, cat in skus}


async def create_request(
    s: AsyncSession, *, user: User, order_no: str, as_type: str, reason_code: str,
    scope: str, quantity: int = 0, order_item_id: int | None = None,
    responsibility: str = "buyer", is_quality_issue: bool = False,
    shipping_insurance: bool = False, conversation_id: str = "console",
    client_msg_id: str | None = None,
) -> CreateResult:
    # ---- ① 锁订单行（04 §10.4 顺序：orders → order_items → requests → tickets）----
    order, items = await load_order_snapshot(s, user_id=user.id, order_no=order_no,
                                             for_update=True)

    # ---- ② 互斥校验：同订单任一活动售后单（BR-AS-010）----
    active = (await s.execute(
        select(AfterSalesRequest).where(
            AfterSalesRequest.order_id == order.id,
            AfterSalesRequest.status.in_(ACTIVE_AFTERSALES_STATUS),
        )
    )).scalars().all()
    if active:
        same_scope = [a for a in active
                      if (a.item_scope or 0) == (order_item_id or 0)]
        code = "ACTIVE_REQUEST_SAME_SCOPE" if same_scope else "ACTIVE_REQUEST_OTHER_SCOPE"
        raise AfterSalesError(code, f"已有进行中的售后单 {active[0].request_no}", 409)

    # ---- ③ 组装规则上下文 ----
    cats = await _category_map(s, items)
    calc_items = [
        RefundableItem(
            order_item_id=i.id, quantity=i.quantity, item_paid_amount=i.item_paid_amount,
            shipping_share=i.shipping_share, refunded_amount=i.refunded_amount,
            category=cats.get(i.sku_id, "general"), item_version=i.version,
        ) for i in items
    ]
    params = await load_rule_params(s)
    facts = OrderFacts(order_id=order.id, order_no=order.order_no, status=order.status,
                       version=order.version, paid_amount=order.paid_amount,
                       shipped_at=order.shipped_at, delivered_at=order.delivered_at)
    req = RefundRequest(
        scope="item" if scope == "item" else "order",
        responsibility="merchant" if responsibility == "merchant" else "buyer",
        is_quality_issue=is_quality_issue, shipping_insurance=shipping_insurance,
        quantity=quantity if scope == "item" else 0,
        order_item_id=order_item_id if scope == "item" else None,
        reason_code=reason_code,
    )
    ctx = RuleContext(order=facts, items=calc_items, request=req, as_type=as_type,
                      scope=req.scope, params=params)
    ev = evaluate(ctx)

    # ---- ④ 拒绝：不建单，直接返回原因 ----
    if ev.result == RESULT_REJECT:
        return CreateResult(None, None, RESULT_REJECT, Decimal("0.00"), 0,
                            ev.reason_codes, ev.notes)

    amount = ev.computation.total if ev.computation else Decimal("0.00")
    scope_key = order_item_id if req.scope == "item" else 0
    # BR-TX-007 修订（D-21）：键必须含 client_msg_id——
    # 网络重发复用同一 client_msg_id → 幂等命中；
    # 单据完结后用户合法再申请 → 新 client_msg_id → 新键，不被旧键永久阻断。
    idem_key = build_create_key(conversation_id, order.order_no, as_type,
                                scope_key or 0, client_msg_id or "none")

    # ---- ⑤ 建单（唯一索引是并发最终防线）----
    now = datetime.now(UTC)
    asr = AfterSalesRequest(
        request_no=build_request_no(), order_id=order.id,
        order_item_id=order_item_id if req.scope == "item" else None,
        user_id=user.id, type=as_type, reason_code=reason_code, status=AS_PENDING_REVIEW,
        applied_amount=amount, risk_score=ev.risk_score, approval_tier=ev.tier,
        snapshot_version=order.version,
        decision_snapshot={"reasons": ev.reason_codes, "notes": ev.notes,
                           "breakdown": ev.computation.amount_breakdown if ev.computation else None},
        create_idem_key=idem_key, created_at=now, updated_at=now,
    )
    s.add(asr)
    try:
        await s.flush()
    except IntegrityError as exc:
        await s.rollback()
        raise AfterSalesError("DUPLICATE_REQUEST", "并发创建冲突，请重试", 409) from exc

    ticket = AfterSalesTicket(ticket_no=build_ticket_no(), request_id=asr.id,
                              status=TICKET_WAITING_APPROVAL if ev.result == RESULT_MANUAL else TICKET_IN_PROGRESS,
                              created_at=now, updated_at=now)
    s.add(ticket)
    await s.flush()
    s.add(TicketEvent(ticket_id=ticket.id, from_status=None, to_status=ticket.status,
                      operator_type=OPERATOR_SYSTEM, remark="售后单创建"))

    # 明细冗余状态（受控冗余，04 §4.2）
    for i in items:
        if req.scope == "order" or i.id == order_item_id:
            i.after_sales_status = ITEM_AS_APPLYING

    # ---- ⑥ 自动通过 or 挂审批 ----
    approval_id: int | None = None
    if ev.result == RESULT_MANUAL:
        rec = await create_approval(
            s, request_id=asr.id, tier=ev.tier, amount=amount, requester_id=user.id,
            summary={"order_no": order.order_no, "amount": str(amount), "tier": ev.tier,
                     "reasons": ev.reason_codes, "notes": ev.notes,
                     "thread_id": conversation_id},
            risk_score=ev.risk_score,
        )
        approval_id = rec.id
        asr.status = AS_PENDING_REVIEW
    elif ev.result == RESULT_PASS:
        sm.assert_transition(asr.status, AS_APPROVED)
        asr.status = AS_APPROVED
        asr.approved_amount = amount
        s.add(TicketEvent(ticket_id=ticket.id, from_status=TICKET_WAITING_APPROVAL,
                          to_status=TICKET_IN_PROGRESS, operator_type=OPERATOR_SYSTEM,
                          remark=f"自动通过（金额 {amount}，风险 {ev.risk_score}）"))

    s.add(AuditLog(actor_type="user", actor_id=user.id, action="aftersales.create",
                   resource_type="after_sales_request", resource_id=asr.request_no,
                   after={"status": asr.status, "amount": str(amount)},
                   result="success", created_at=now))
    await s.flush()

    return CreateResult(asr.request_no, asr.status, ev.result, amount, ev.tier,
                        ev.reason_codes, ev.notes, approval_id,
                        requires_intercept=needs_intercept(ctx), request_id=asr.id)


async def get_request(s: AsyncSession, request_no: str) -> tuple[AfterSalesRequest, AfterSalesTicket | None]:
    asr = await s.scalar(select(AfterSalesRequest).where(AfterSalesRequest.request_no == request_no))
    if asr is None:
        raise AfterSalesError("REQUEST_NOT_FOUND", "售后单不存在", 404)
    ticket = await s.scalar(select(AfterSalesTicket).where(AfterSalesTicket.request_id == asr.id))
    return asr, ticket


async def transition(s: AsyncSession, request_no: str, target: str, *,
                     operator: str = OPERATOR_SYSTEM,
                     remark: str = "") -> AfterSalesRequest:
    asr, ticket = await get_request(s, request_no)
    sm.assert_transition(asr.status, target)
    prev = asr.status
    asr.status = target
    asr.updated_at = datetime.now(UTC)
    if ticket is not None:
        s.add(TicketEvent(ticket_id=ticket.id, from_status=prev, to_status=target,
                          operator_type=OPERATOR_SYSTEM, remark=remark or f"{prev} -> {target}"))
    await s.flush()
    return asr
