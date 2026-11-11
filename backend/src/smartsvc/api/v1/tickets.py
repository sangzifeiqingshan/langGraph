"""客服工单 API（最终交付冲刺）：创建/列表/详情/分配/状态流转/内部备注/回复。"""
from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of, require_perm
from smartsvc.api.errors import NotFoundError, PermissionDenied
from smartsvc.constants import (
    OPERATOR_AGENT,
    OPERATOR_CUSTOMER,
    PERM_AUDIT_READ,
    TK_SLA_HOURS,
    TK_TRANSITIONS,
)
from smartsvc.models import SupportTicket, SupportTicketEvent

router = APIRouter(prefix="/tickets", tags=["tickets"])

STATUSES = {"new", "assigned", "in_progress", "waiting_customer",
            "waiting_internal", "resolved", "closed", "reopened"}
PRIORITIES = {"low", "normal", "high", "urgent"}


def _sla_due(priority: str) -> dt.datetime | None:
    hours = TK_SLA_HOURS.get(priority)
    return (datetime_now() + dt.timedelta(hours=hours)) if hours else None


def datetime_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _new_ticket_no() -> str:
    d = datetime_now().strftime("%Y%m%d")
    return f"TK{d}-{uuid.uuid4().hex[:6].upper()}"


async def _load(db: DbSession, ticket_no: str) -> SupportTicket:
    t = await db.scalar(select(SupportTicket).where(SupportTicket.ticket_no == ticket_no))
    if t is None:
        raise NotFoundError("工单不存在")
    return t


def _can_operate(t: SupportTicket, user, perms: set[str]) -> bool:
    if "aftersales:retry_execute" in perms or "audit:read" in perms:
        return True   # admin/supervisor 视角
    return False


@router.post("", summary="创建客服工单",
             description="客户或客服创建；涉及转人工时由系统自动调用（conversation 关联）")
async def create(payload: dict, db: DbSession, user: CurrentUser) -> dict:
    title = str(payload.get("title") or "").strip()[:120]
    desc = str(payload.get("description") or "").strip()
    priority = payload.get("priority", "normal")
    if not title:
        raise PermissionDenied("工单标题不能为空")
    if priority not in PRIORITIES:
        priority = "normal"
    order_no = payload.get("order_no") or None
    conv_id = payload.get("conversation_id") or None

    # 权限：客户只能以自己名义建单；客服可代理（aftersales:create:proxy）
    perms = await permissions_of(db, user)
    customer_id = user.id
    if PERM_AUDIT_READ in perms and payload.get("customer_id"):
        customer_id = int(payload["customer_id"])

    t = SupportTicket(
        ticket_no=_new_ticket_no(), customer_id=customer_id, order_no=order_no,
        conversation_id=conv_id, title=title, description=desc,
        priority=priority, status="new", sla_due_at=_sla_due(priority),
    )
    db.add(t)
    await db.flush()
    db.add(SupportTicketEvent(ticket_id=t.id, type="status_change",
                              to_status="new", operator_id=user.id,
                              operator_type=OPERATOR_CUSTOMER,
                              content="工单创建"))
    await db.flush()
    return {"ticket_no": t.ticket_no, "status": t.status, "priority": t.priority,
            "sla_due_at": t.sla_due_at.isoformat() if t.sla_due_at else None}


@router.get("", summary="工单列表",
            description="客服/管理员看全部（可按状态/处理人筛选）；customer 仅本人")
async def list_tickets(db: DbSession, user: CurrentUser,
                       status: str | None = None, mine: int = Query(default=0),
                       limit: int = Query(default=20, le=100)) -> dict:
    perms = await permissions_of(db, user)
    stmt = select(SupportTicket).order_by(SupportTicket.id.desc()).limit(limit)
    if "audit:read" not in perms:
        stmt = stmt.where(SupportTicket.customer_id == user.id)
    if status:
        stmt = stmt.where(SupportTicket.status == status)
    if mine:
        stmt = stmt.where(SupportTicket.assignee_id == user.id)
    rows = (await db.execute(stmt)).scalars().all()
    return {"items": [{
        "ticket_no": t.ticket_no, "title": t.title, "priority": t.priority,
        "status": t.status, "assignee_id": t.assignee_id,
        "created_at": t.created_at.isoformat(),
        "sla_due_at": t.sla_due_at.isoformat() if t.sla_due_at else None,
    } for t in rows]}


@router.get("/{ticket_no}", summary="工单详情",
            description="工单 + 事件流（internal 事件对客户隐藏）")
async def detail(ticket_no: str, db: DbSession, user: CurrentUser) -> dict:
    t = await _load(db, ticket_no)
    perms = await permissions_of(db, user)
    is_staff = "audit:read" in perms or t.assignee_id == user.id
    if t.customer_id != user.id and not is_staff:
        raise PermissionDenied("无权查看该工单")
    events = (await db.execute(
        select(SupportTicketEvent).where(SupportTicketEvent.ticket_id == t.id)
        .order_by(SupportTicketEvent.id))).scalars().all()
    visible = [e for e in events if is_staff or not e.internal]
    return {
        "ticket_no": t.ticket_no, "title": t.title, "description": t.description,
        "priority": t.priority, "status": t.status, "order_no": t.order_no,
        "assignee_id": t.assignee_id, "conversation_id": t.conversation_id,
        "sla_due_at": t.sla_due_at.isoformat() if t.sla_due_at else None,
        "result": t.result,
        "events": [{
            "type": e.type, "from": e.from_status, "to": e.to_status,
            "operator_type": e.operator_type, "internal": e.internal,
            "content": e.content, "at": e.created_at.isoformat(),
        } for e in visible],
    }


@router.get("/sla/stats", summary="SLA 统计",
            description="工单超时/即将超时统计（基于 sla_due_at 与当前时间；需 audit:read）")
async def sla_stats(db: DbSession, _: object = Depends(require_perm(PERM_AUDIT_READ))) -> dict:
    now = datetime_now()
    soon = now + dt.timedelta(hours=2)
    open_rows = (await db.execute(
        select(SupportTicket).where(
            SupportTicket.sla_due_at.is_not(None),
            SupportTicket.status.in_(("new", "assigned", "in_progress",
                                      "waiting_customer", "waiting_internal"))))).scalars().all()
    def _aware(d):
        return d if d.tzinfo else d.replace(tzinfo=dt.UTC)

    overdue = [t for t in open_rows if _aware(t.sla_due_at) < now]
    due_soon = [t for t in open_rows if now <= _aware(t.sla_due_at) <= soon]
    met = (await db.scalar(
        select(func.count(SupportTicket.id)).where(
            SupportTicket.resolved_at.is_not(None)))) or 0
    return {"overdue": len(overdue),
            "overdue_tickets": [t.ticket_no for t in overdue],
            "due_soon": len(due_soon),
            "resolved_total": met}


@router.post("/{ticket_no}/assign", summary="分配/转派工单",
             description="客服分配或转派处理人；记录事件")
async def assign(ticket_no: str, payload: dict, db: DbSession, user: CurrentUser) -> dict:
    if "audit:read" not in await permissions_of(db, user):
        raise PermissionDenied("需要客服权限")
    t = await _load(db, ticket_no)
    assignee = int(payload.get("assignee_id") or 0)
    if not assignee:
        raise PermissionDenied("assignee_id 不能为空")
    prev, t.assignee_id = t.assignee_id, assignee
    if t.status == "new":
        t.status = "assigned"
    db.add(SupportTicketEvent(ticket_id=t.id, type="status_change",
                              from_status=prev, to_status=t.status,
                              operator_id=user.id, operator_type=OPERATOR_AGENT,
                              content=f"分配给处理人 #{assignee}"))
    await db.flush()
    return {"ticket_no": t.ticket_no, "status": t.status, "assignee_id": t.assignee_id}


@router.post("/{ticket_no}/status", summary="工单状态流转",
             description="服务端校验合法转换；resolved/closed 记录时间戳")
async def change_status(ticket_no: str, payload: dict, db: DbSession,
                        user: CurrentUser) -> dict:
    if "audit:read" not in await permissions_of(db, user):
        raise PermissionDenied("需要客服权限")
    t = await _load(db, ticket_no)
    target = str(payload.get("status") or "")
    if target not in STATUSES:
        raise PermissionDenied(f"未知状态 {target}")
    allowed = TK_TRANSITIONS.get(t.status, set())
    if target not in allowed:
        raise PermissionDenied(f"非法状态流转 {t.status} -> {target}")
    prev = t.status
    t.status = target
    now = datetime_now()
    if target == "resolved":
        t.resolved_at = now
        t.result = payload.get("result") or t.result
    elif target == "closed":
        t.closed_at = now
    db.add(SupportTicketEvent(ticket_id=t.id, type="status_change",
                              from_status=prev, to_status=target,
                              operator_id=user.id, operator_type=OPERATOR_AGENT,
                              content=payload.get("reason")))
    await db.flush()
    return {"ticket_no": t.ticket_no, "status": t.status,
            "resolved_at": t.resolved_at.isoformat() if t.resolved_at else None,
            "closed_at": t.closed_at.isoformat() if t.closed_at else None}


@router.post("/{ticket_no}/notes", summary="添加备注/回复",
             description="internal=true 为内部备注（客户不可见）；false 为客户可见回复")
async def add_note(ticket_no: str, payload: dict, db: DbSession,
                   user: CurrentUser) -> dict:
    t = await _load(db, ticket_no)
    perms = await permissions_of(db, user)
    is_staff = "audit:read" in perms or t.assignee_id == user.id
    internal = bool(payload.get("internal")) and is_staff
    content = str(payload.get("content") or "").strip()
    if not content:
        raise PermissionDenied("内容不能为空")
    op_type = OPERATOR_AGENT if is_staff else OPERATOR_CUSTOMER
    db.add(SupportTicketEvent(ticket_id=t.id, type="note" if internal else "reply",
                              operator_id=user.id, operator_type=op_type,
                              internal=internal, content=content))
    # 首次响应 SLA
    if is_staff and t.first_response_at is None:
        t.first_response_at = datetime_now()
    await db.flush()
    return {"ticket_no": t.ticket_no, "internal": internal}
