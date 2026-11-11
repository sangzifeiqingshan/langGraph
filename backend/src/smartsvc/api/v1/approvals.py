"""审批接口：待办列表 + 决策（决策后触发执行，等价于图 resume 后的 execute_operation）。

设计对应：03 §12.2（decide → resume）、§12.5（乐观并发）、BR-AP-003（禁自审）。
"""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy import select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of
from smartsvc.api.errors import PermissionDenied
from smartsvc.constants import (
    AS_APPROVED,
    AS_REJECTED,
    OPERATOR_APPROVER,
    PERM_APPROVAL_T1,
    PERM_APPROVAL_T2,
    TICKET_COMPLETED,
    TIER_1,
    TIER_2,
)
from smartsvc.domain.approval import service as ap_service
from smartsvc.domain.refund.service import execute_refund
from smartsvc.graph.builder import get_graph, graph_config
from smartsvc.infra.db.session import get_sessionmaker
from smartsvc.models import (
    AfterSalesRequest,
    AfterSalesTicket,
    ApprovalRecord,
    AuditLog,
    TicketEvent,
)

router = APIRouter(prefix="/approvals", tags=["approvals"])


class DecideIn(BaseModel):
    approve: bool
    comment: str = Field(min_length=5, max_length=500)


@router.get("", summary="待办审批列表",
             description="按当前用户拥有的审批层级（tier1/tier2）返回待办")
async def list_pending(db: DbSession, user: CurrentUser,
                       status: str = "pending") -> dict:
    perms = await permissions_of(db, user)
    tiers = []
    if PERM_APPROVAL_T1 in perms:
        tiers.append(TIER_1)
    if PERM_APPROVAL_T2 in perms:
        tiers.append(TIER_2)
    if not tiers:
        raise PermissionDenied("无审批权限")
    stmt = (select(ApprovalRecord).where(ApprovalRecord.status == status,
                                         ApprovalRecord.tier.in_(tiers))
            .order_by(ApprovalRecord.created_at))
    rows = (await db.execute(stmt)).scalars().all()
    return {"items": [{
        "id": r.id, "approval_no": r.approval_no, "request_id": r.request_id,
        "tier": r.tier, "amount": str(r.amount), "risk_score": str(r.risk_score or 0),
        "summary": r.summary, "requester_id": r.requester_id,
        "created_at": r.created_at.isoformat(),
    } for r in rows]}


@router.post("/{approval_id}/decide", summary="审批决策",
             description="乐观并发决策（禁止自审/越权/重复决策，重复返回 409）。\n通过后自动 resume 图并执行退款；若 thread 无检查点则直连执行。\n意见最少 5 字符（审计要求）。")
async def decide(approval_id: int, payload: DecideIn, db: DbSession,
                 user: CurrentUser) -> dict:
    perms = await permissions_of(db, user)
    tiers = tuple(t for t, p in ((TIER_1, PERM_APPROVAL_T1), (TIER_2, PERM_APPROVAL_T2))
                  if p in perms)
    if not tiers:
        raise PermissionDenied("无审批权限")

    rec = await ap_service.decide(db, approval_id=approval_id, decided_by=user.id,
                                  approve=payload.approve, comment=payload.comment,
                                  allowed_tiers=tiers)

    req = await db.get(AfterSalesRequest, rec.request_id)
    assert req is not None
    ticket = await db.scalar(select(AfterSalesTicket).where(
        AfterSalesTicket.request_id == req.id))
    prev = req.status

    db.add(AuditLog(actor_type="user", actor_id=user.id, action="approval.decide",
                    resource_type="approval_record", resource_id=rec.approval_no,
                    after={"status": rec.status, "comment": rec.comment}, result="success"))

    if not payload.approve:
        req.status = AS_REJECTED
        if ticket is not None:
            ticket.status = TICKET_COMPLETED
            db.add(TicketEvent(ticket_id=ticket.id, from_status=prev, to_status="rejected",
                               operator_type=OPERATOR_APPROVER, remark=payload.comment))
        await db.flush()
        return {"approval_no": rec.approval_no, "status": "rejected",
                "request_status": req.status}

    req.status = AS_APPROVED
    req.approved_amount = rec.amount
    if ticket is not None:
        db.add(TicketEvent(ticket_id=ticket.id, from_status=prev, to_status="approved",
                           operator_type=OPERATOR_APPROVER, remark=payload.comment))
    await db.flush()
    # 决策必须先落库再执行（03 §12.2）
    await db.commit()

    graph = None
    thread_id = (rec.summary or {}).get("thread_id")
    if thread_id:
        # 只有该 thread 真的存在检查点时才 resume；
        # 非图路径创建的售后单（thread 无 checkpoint）回退为直连执行，避免"伪恢复"。
        graph = await get_graph()
        snap = await graph.aget_state(graph_config(str(thread_id)))
        if snap is None or not snap.values:
            thread_id = None

    if thread_id and graph is not None:
        # 真实 resume：Command(resume=...) 让 approval_gate 之后的节点继续执行
        out = await graph.ainvoke(
            Command(resume={"approval_id": rec.id, "status": "approved"}),
            config=graph_config(str(thread_id)))
        executed = [op for op in (out.get("executed_ops") or []) if op.get("op") == "refund"]
        return {"approval_no": rec.approval_no, "status": "approved",
                "resumed": True, "thread_id": thread_id,
                "execution": {"status": executed[0]["status"] if executed else "unknown",
                              "refund_no": executed[0].get("refund_no") if executed else None},
                "final_answer": out.get("final_answer"),
                "steps": out.get("step_count"),
                "errors": out.get("errors", [])}

    # 无图上下文（非图路径创建的售后单）：直接调用执行服务
    result = await execute_refund(
        session_factory=get_sessionmaker(), request_id=req.id, approval_id=rec.id,
        run_id=f"approval-{rec.id}", amount=Decimal(rec.amount),
    )
    return {"approval_no": rec.approval_no, "status": "approved",
            "resumed": False, "execution": result}
