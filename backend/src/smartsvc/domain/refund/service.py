"""退款执行服务：三段事务 + 审批认领 + 幂等（03 §12.6 / 04 §10.2）。

固定顺序（不可交换）：
  ① 校验已成功的退款流水（图内 executed_ops 之外的二次防线）
  ② 认领审批结论（consumed_at 条件 UPDATE）
  ③ 认领幂等键（唯一索引）
  ④ execution_attempt += 1
  ⑤ 事务提交后调用网关
  ⑥ 新事务回写结果
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from smartsvc.constants import (
    AS_EXECUTION_FAILED,
    AS_REFUNDED,
    AS_REFUNDING,
    IDEM_FAILED,
    IDEM_SUCCESS,
    IDEM_UNKNOWN,
    OPERATOR_SYSTEM,
    REFUND_FAILED,
    REFUND_PROCESSING,
    REFUND_SUCCESS,
    REFUND_UNKNOWN,
    TICKET_COMPLETED,
    TICKET_EXECUTING,
    TICKET_IN_PROGRESS,
)
from smartsvc.domain.aftersales import state_machine as sm
from smartsvc.domain.approval.service import ApprovalAlreadyConsumed, consume_approval
from smartsvc.domain.idempotency.service import (
    OperationInProgress,
    acquire,
    build_refund_key,
    complete,
)
from smartsvc.domain.refund import gateway as gw_module
from smartsvc.domain.refund.gateway import ConnectFailed, ReadTimeout, Rejected
from smartsvc.infra import metrics
from smartsvc.models import (
    AfterSalesRequest,
    Order,
    OrderItem,
    Payment,
    RefundTransaction,
    TicketEvent,
)


class RefundError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}")
        self.code = code


def build_refund_no() -> str:
    return f"RF{datetime.now(UTC):%Y%m%d%H%M%S}{uuid.uuid4().hex[:6].upper()}"


async def execute_refund(
    *, session_factory: async_sessionmaker[AsyncSession], request_id: int,
    approval_id: int | None, run_id: str, amount: Decimal,
) -> dict[str, Any]:
    """执行退款。返回结构化结果，不抛业务异常（由调用方决定话术）。"""
    # ---------- 阶段 0：读现状（只读） ----------
    async with session_factory() as s:
        req = await s.get(AfterSalesRequest, request_id)
        if req is None:
            raise RefundError("REQUEST_NOT_FOUND")
        existing = await s.scalar(
            select(RefundTransaction).where(
                RefundTransaction.request_id == request_id,
                RefundTransaction.status.in_([REFUND_SUCCESS, REFUND_PROCESSING, REFUND_UNKNOWN]),
            )
        )
        if existing is not None:
            # D-28：PROCESSING / UNKNOWN 流水存在时必须短路，否则会重复建 RefundTransaction
            if existing.status == REFUND_SUCCESS:
                return {"status": "already_succeeded", "refund_no": existing.refund_no,
                        "amount": str(existing.amount), "idempotent_hit": True}
            if existing.status == REFUND_PROCESSING:
                return {"status": "in_progress", "refund_no": existing.refund_no,
                        "idempotent_hit": True}
            if existing.status == REFUND_UNKNOWN:
                # 结果未知：禁止重试，只能走对账（reconcile）
                return {"status": "unknown", "requires_reconciliation": True,
                        "refund_no": existing.refund_no}
        payment = await s.scalar(select(Payment).where(Payment.order_id == req.order_id,
                                                      Payment.status.in_(["success", "partial_refunded"])))
        if payment is None:
            raise RefundError("PAYMENT_NOT_FOUND")
        payment_id = payment.id
        payment_no = payment.payment_no
        request_no = req.request_no
        channel = payment.channel
        current_status = req.status

    # 状态前置校验：只有 approved/refunding 允许执行
    if current_status not in (AS_REFUNDING, "approved"):
        if current_status == AS_REFUNDED:
            return {"status": "already_succeeded", "idempotent_hit": True}
        raise RefundError("ILLEGAL_STATE_TRANSITION", f"status={current_status}")

    # 自动通过路径没有审批单，用 "auto" 作为审批维度占位（幂等键仍唯一）
    idem_key = build_refund_key(request_no, approval_id if approval_id is not None else "auto",
                                amount)

    # ---------- 阶段 1：认领（短事务，提交后才能调用外部） ----------
    async with session_factory() as s:
        if approval_id is not None:
            try:
                await consume_approval(s, approval_id=approval_id, run_id=run_id)
            except ApprovalAlreadyConsumed:
                return {"status": "approval_already_consumed", "idempotent_hit": True}

        acq = await acquire(s, key=idem_key, scope="aftersales.refund", biz_ref=request_no)
        if not acq.acquired:
            if acq.status == IDEM_SUCCESS:
                return {"status": "already_succeeded", "snapshot": acq.snapshot,
                        "idempotent_hit": True}
            if acq.status == IDEM_UNKNOWN:
                return {"status": "unknown", "requires_reconciliation": True}
            if acq.status == IDEM_FAILED:
                return {"status": "failed", "error_code": acq.error_code}
            raise OperationInProgress(idem_key)

        req = await s.get(AfterSalesRequest, request_id)
        assert req is not None
        if req.status == "approved":
            sm.assert_transition(req.status, AS_REFUNDING)
            req.status = AS_REFUNDING
        req.execution_attempt = (req.execution_attempt or 0) + 1
        req.updated_at = datetime.now(UTC)
        attempt = req.execution_attempt

        refund_no = build_refund_no()
        rt = RefundTransaction(
            refund_no=refund_no, request_id=request_id, payment_id=payment_id,
            amount=amount, channel=channel, status=REFUND_PROCESSING,
            idem_key=idem_key, attempt=attempt,
        )
        s.add(rt)
        try:
            await s.commit()
        except IntegrityError:
            await s.rollback()
            return {"status": "conflict", "error_code": "DUPLICATE_REFUND"}

    # ---------- 阶段 2：调用网关（绝不在事务内） ----------
    g = gw_module.get_gateway()
    gateway_refund_no: str | None = None
    outcome: str
    error_code: str | None = None
    try:
        res = await g.refund(payment_no=payment_no, amount=amount, idem_key=idem_key)
        outcome = res.outcome.value
        gateway_refund_no = res.gateway_refund_no
    except ConnectFailed:
        outcome = "not_sent"          # 请求未发出
    except ReadTimeout:
        outcome = "unknown"           # 已发出、响应丢失
        error_code = "GATEWAY_TIMEOUT"
    except Rejected as exc:
        outcome = "failed"
        error_code = str(exc)

    # ---------- 阶段 3：回写（新事务） ----------
    async with session_factory() as s:
        rt = await s.scalar(select(RefundTransaction).where(RefundTransaction.refund_no == refund_no))
        req = await s.get(AfterSalesRequest, request_id)
        assert rt is not None and req is not None

        metrics.inc("smartsvc_refund_total", status=outcome)
        if outcome == "success":
            rt.status = REFUND_SUCCESS
            rt.gateway_refund_no = gateway_refund_no
            rt.executed_at = datetime.now(UTC)
            req.refunded_amount = (req.refunded_amount or Decimal("0")) + amount
            req.status = AS_REFUNDED
            req.version = req.version + 1
            req.updated_at = datetime.now(UTC)
            # 同步明细行（04 §10.5：明细退款金额变化必须递增订单与明细版本）
            lines = ((req.decision_snapshot or {}).get("breakdown") or {}).get("lines") or []
            amount_map = {ln["order_item_id"]: Decimal(ln["amount"]) for ln in lines}
            for item in (await s.execute(
                    select(OrderItem).where(OrderItem.order_id == req.order_id))).scalars():
                if item.id in amount_map:
                    item.refunded_amount = Decimal(item.refunded_amount) + amount_map[item.id]
                    item.version = item.version + 1
                    item.after_sales_status = "completed"
            order = await s.get(Order, req.order_id)
            if order is not None:
                order.version = order.version + 1
                order.updated_at = datetime.now(UTC)
            await complete(s, key=idem_key, status=IDEM_SUCCESS,
                           snapshot={"refund_no": refund_no, "amount": str(amount),
                                     "gateway_refund_no": gateway_refund_no})
            await _touch_ticket(s, request_id, TICKET_EXECUTING, TICKET_COMPLETED, OPERATOR_SYSTEM,
                                f"退款成功 {amount}")
        elif outcome == "failed":
            rt.status = REFUND_FAILED
            req.status = AS_EXECUTION_FAILED
            req.updated_at = datetime.now(UTC)
            await complete(s, key=idem_key, status=IDEM_FAILED, error_code=error_code)
            await _touch_ticket(s, request_id, TICKET_EXECUTING, TICKET_IN_PROGRESS, OPERATOR_SYSTEM,
                                f"退款失败 {error_code}")
        elif outcome == "unknown":
            rt.status = REFUND_UNKNOWN
            req.status = AS_EXECUTION_FAILED
            req.updated_at = datetime.now(UTC)
            await complete(s, key=idem_key, status=IDEM_UNKNOWN, error_code=error_code)
            await _touch_ticket(s, request_id, TICKET_EXECUTING, TICKET_IN_PROGRESS, OPERATOR_SYSTEM,
                                "退款结果未知，待对账")
        else:  # not_sent：回滚为 approved，允许安全重试
            await s.delete(rt)
            req.status = "approved"
            req.updated_at = datetime.now(UTC)
            from smartsvc.domain.idempotency.service import reset_for_retry
            await reset_for_retry(s, key=idem_key)
            await s.commit()
            return {"status": "retryable", "error_code": "NOT_SENT", "attempt": attempt}

        await s.commit()

    return {"status": outcome, "refund_no": refund_no, "amount": str(amount),
            "gateway_refund_no": gateway_refund_no, "error_code": error_code,
            "attempt": attempt, "idempotent_hit": False}


async def _touch_ticket(s: AsyncSession, request_id: int, from_status: str,
                        to_status: str, operator_type: str, remark: str) -> None:
    from smartsvc.models import AfterSalesTicket

    ticket = await s.scalar(select(AfterSalesTicket).where(AfterSalesTicket.request_id == request_id))
    if ticket is None:
        return
    ticket.status = to_status
    ticket.updated_at = datetime.now(UTC)
    s.add(TicketEvent(ticket_id=ticket.id, from_status=from_status, to_status=to_status,
                      operator_type=operator_type, remark=remark))


async def reconcile(session_factory: async_sessionmaker[AsyncSession], *, request_id: int) -> dict:
    """对账：把 unknown 收敛为 success / failed（03 §13.4）。"""
    async with session_factory() as s:
        rt = await s.scalar(
            select(RefundTransaction).where(RefundTransaction.request_id == request_id,
                                            RefundTransaction.status == REFUND_UNKNOWN)
        )
        if rt is None:
            return {"status": "nothing_to_reconcile"}
        g = gw_module.get_gateway()
        res = await g.query_refund(idem_key=rt.idem_key)
        succeeded = res.outcome.value == "success"
        rt.status = REFUND_SUCCESS if succeeded else REFUND_FAILED
        req = await s.get(AfterSalesRequest, request_id)
        if req is not None:
            req.status = AS_REFUNDED if succeeded else AS_EXECUTION_FAILED
        from smartsvc.domain.idempotency.service import reconcile_unknown
        await reconcile_unknown(s, key=rt.idem_key, succeeded=succeeded)
        await s.commit()
        return {"status": "reconciled", "succeeded": succeeded}
