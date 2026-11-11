"""售后接口：申请、查询、撤销、补偿执行。"""
from __future__ import annotations

import logging
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of, require_perm
from smartsvc.api.errors import PermissionDenied
from smartsvc.constants import (
    PERM_AS_CREATE_PROXY,
    PERM_AS_CREATE_SELF,
    PERM_AS_RETRY_EXECUTE,
    PERM_ORDER_READ_ANY,
)
from smartsvc.domain.aftersales import service as as_service
from smartsvc.domain.aftersales import state_machine as sm
from smartsvc.domain.refund.service import execute_refund
from smartsvc.infra.db.session import get_sessionmaker
from smartsvc.models import AfterSalesRequest, ApprovalRecord, TicketEvent
from smartsvc.schemas.aftersales import CreateIn, CreateOut

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/aftersales", tags=["aftersales"])


@router.post("", response_model=CreateOut,
             summary="申请售后",
             description="加载订单快照 → 互斥校验 → 规则评估（时效/类目/风险）→ 建单；\n自动通过（≤500 元且风险低）时同步执行退款，需审批时返回 approval_id。\n同一 client_msg_id 重发幂等返回首单；同范围已有活动单返回 409。")
async def create(payload: CreateIn, db: DbSession, user: CurrentUser) -> CreateOut:
    perms = await permissions_of(db, user)
    if user.id and PERM_AS_CREATE_SELF not in perms and PERM_AS_CREATE_PROXY not in perms:
        raise PermissionDenied("缺少创建售后单权限")
    res = await as_service.create_request(
        db, user=user, order_no=payload.order_no, as_type=payload.type,
        reason_code=payload.reason_code, scope=payload.scope, quantity=payload.quantity,
        order_item_id=payload.order_item_id, responsibility=payload.responsibility,
        is_quality_issue=payload.is_quality_issue,
        shipping_insurance=payload.shipping_insurance,
        conversation_id=payload.conversation_id,
        client_msg_id=payload.client_msg_id,
    )
    # 自动通过：无需审批，直接进入执行（等价于图中 approval_gate 的 auto 分支）。
    # D-27：执行结果必须回传给调用方，异常不 500（建单已提交，客户端可凭单号重试执行）
    execution: dict | None = None
    final_status = res.status
    if res.result == "pass" and res.status == "approved" and res.request_no:
        await db.commit()
        try:
            execution = await execute_refund(
                session_factory=get_sessionmaker(), request_id=res.request_id,
                approval_id=None, run_id=f"auto-{res.request_no}",
                amount=Decimal(res.amount))
        except Exception as exc:  # noqa: BLE001
            logger.exception("auto refund failed for %s", res.request_no)
            execution = {"status": "pending", "error": str(exc)}
        else:
            # 按 execute_refund 实际回写的 DB 状态映射给用户
            final_status = {
                "success": "refunded",
                "failed": "execution_failed",
                "unknown": "execution_failed",
            }.get(execution.get("status"), res.status)
    return CreateOut(
        request_no=res.request_no, status=final_status, result=res.result,
        amount=str(res.amount), tier=res.tier, reason_codes=res.reason_codes,
        notes=res.notes, approval_id=res.approval_id,
        requires_intercept=res.requires_intercept, execution=execution,
    )


@router.get("", summary="售后单列表",
             description="分页列出售后单；无 order:read:any 权限时仅返回本人单据")
async def list_requests(db: DbSession, user: CurrentUser,
                        status: str | None = None,
                        limit: int = Query(default=20, le=100)) -> dict:
    perms = await permissions_of(db, user)
    stmt = select(AfterSalesRequest).order_by(AfterSalesRequest.id.desc()).limit(limit)
    if PERM_ORDER_READ_ANY not in perms:
        stmt = stmt.where(AfterSalesRequest.user_id == user.id)
    if status:
        stmt = stmt.where(AfterSalesRequest.status == status)
    rows = (await db.execute(stmt)).scalars().all()
    return {"items": [{
        "request_no": r.request_no, "order_id": r.order_id, "type": r.type,
        "status": r.status, "amount": str(r.approved_amount or r.applied_amount),
        "tier": r.approval_tier, "created_at": r.created_at.isoformat(),
    } for r in rows]}


@router.get("/{request_no}", summary="售后单详情",
             description="返回售后单、工单、审批与状态流转事件")
async def detail(request_no: str, db: DbSession, user: CurrentUser) -> dict:
    req, ticket = await as_service.get_request(db, request_no)
    perms = await permissions_of(db, user)
    if req.user_id != user.id and PERM_ORDER_READ_ANY not in perms:
        raise PermissionDenied("无权查看该售后单")
    events = []
    if ticket is not None:
        rows = (await db.execute(
            select(TicketEvent).where(TicketEvent.ticket_id == ticket.id)
            .order_by(TicketEvent.created_at)
        )).scalars().all()
        events = [{"from": e.from_status, "to": e.to_status, "operator": e.operator_type,
                   "remark": e.remark, "at": e.created_at.isoformat()} for e in rows]
    approval = await db.scalar(
        select(ApprovalRecord).where(ApprovalRecord.request_id == req.id)
        .order_by(ApprovalRecord.id.desc())
    )
    return {
        "request_no": req.request_no, "type": req.type, "status": req.status,
        "reason_code": req.reason_code,
        "applied_amount": str(req.applied_amount),
        "approved_amount": str(req.approved_amount) if req.approved_amount is not None else None,
        "refunded_amount": str(req.refunded_amount),
        "risk_score": str(req.risk_score) if req.risk_score is not None else None,
        "tier": req.approval_tier, "execution_attempt": req.execution_attempt,
        "snapshot_version": req.snapshot_version,
        "decision": req.decision_snapshot,
        "ticket": {"ticket_no": ticket.ticket_no, "status": ticket.status} if ticket else None,
        "approval": ({"approval_no": approval.approval_no, "status": approval.status,
                      "tier": approval.tier, "consumed_at":
                      approval.consumed_at.isoformat() if approval.consumed_at else None}
                     if approval else None),
        "events": events,
    }


@router.post("/{request_no}/cancel", summary="撤销售后单",
             description="仅 pending_review / approved / waiting_return 可撤销")
async def cancel(request_no: str, db: DbSession, user: CurrentUser) -> dict:
    req, ticket = await as_service.get_request(db, request_no)
    perms = await permissions_of(db, user)
    if req.user_id != user.id and PERM_ORDER_READ_ANY not in perms:
        raise PermissionDenied("无权撤销该售后单")
    if not sm.can_cancel(req.status):
        raise as_service.AfterSalesError("CANNOT_CANCEL", f"当前状态 {req.status} 不可撤销", 409)
    prev = req.status
    req.status = "cancelled"
    if ticket is not None:
        ticket.status = "closed"
        db.add(TicketEvent(ticket_id=ticket.id, from_status=prev, to_status="cancelled",
                           operator_type="agent" if user.id != req.user_id else "system",
                           remark="用户撤销"))
    await db.flush()
    return {"request_no": req.request_no, "status": req.status}


@router.post("/{request_no}/retry-execute", summary="补偿执行退款",
             description="仅对执行失败且对账确认未退款的单据开放（需 aftersales:retry_execute）")
async def retry_execute(request_no: str, db: DbSession,
                        _dep=Depends(require_perm(PERM_AS_RETRY_EXECUTE))) -> dict:
    req, _ticket = await as_service.get_request(db, request_no)
    from smartsvc.models import IdempotencyKey

    approval = await db.scalar(
        select(ApprovalRecord).where(ApprovalRecord.request_id == req.id,
                                     ApprovalRecord.status == "approved")
        .order_by(ApprovalRecord.id.desc())
    )
    if approval is None:
        raise as_service.AfterSalesError("NO_APPROVAL", "无已通过的审批记录", 409)

    idem = await db.scalar(
        select(IdempotencyKey).where(IdempotencyKey.biz_ref == req.request_no).order_by(
            IdempotencyKey.id.desc())
    )
    ok, code = sm.can_retry_execute(req.status, idem.status if idem else None)
    if not ok:
        raise as_service.AfterSalesError(code,
                                         "仅对执行失败且对账确认未退款的单据开放补偿", 409)

    amount = approval.amount
    return await execute_refund(
        session_factory=get_sessionmaker(), request_id=req.id,
        approval_id=approval.id, run_id=f"retry-{req.request_no}", amount=Decimal(amount),
    )
