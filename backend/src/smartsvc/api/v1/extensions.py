"""前端产品化新增的只读接口（订单列表 / 会话列表 / KB 文档列表 / 用户列表）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of, require_perm
from smartsvc.constants import PERM_AUDIT_READ
from smartsvc.models import (
    Conversation,
    KbDocument,
    Message,
    Order,
    OrderItem,
    Role,
    User,
    UserRole,
)

orders_ext = APIRouter(prefix="/orders", tags=["orders"])


@orders_ext.get("", summary="订单列表",
                description="分页列出订单；customer 仅本人，带 order:read:any 可见全部")
async def list_orders(db: DbSession, user: CurrentUser,
                      status: str | None = None, limit: int = Query(default=20, le=100),
                      offset: int = Query(default=0, ge=0)) -> dict:
    perms = await permissions_of(db, user)
    stmt = select(Order).order_by(Order.id.desc()).limit(limit).offset(offset)
    count_stmt = select(func.count(Order.id))
    if "order:read:any" not in perms:
        stmt = stmt.where(Order.user_id == user.id)
        count_stmt = count_stmt.where(Order.user_id == user.id)
    if status:
        stmt = stmt.where(Order.status == status)
        count_stmt = count_stmt.where(Order.status == status)
    total = (await db.scalar(count_stmt)) or 0
    rows = (await db.execute(stmt)).scalars().all()
    items = []
    for o in rows:
        n_items = (await db.scalar(
            select(func.count(OrderItem.id)).where(OrderItem.order_id == o.id))) or 0
        items.append({
            "order_no": o.order_no, "status": o.status,
            "paid_amount": str(o.paid_amount), "items": n_items,
            "placed_at": o.placed_at.isoformat(),
        })
    return {"total": total, "items": items}


chat_ext = APIRouter(prefix="/chat", tags=["chat"])


@chat_ext.get("/conversations", summary="会话列表",
              description="最近会话（客服工作台左侧列表）")
async def list_conversations(db: DbSession, user: CurrentUser,
                             limit: int = Query(default=20, le=50)) -> dict:
    rows = (await db.execute(
        select(Conversation, func.count(Message.id))
        .outerjoin(Message, Message.conversation_id == Conversation.id)
        .group_by(Conversation.id)
        .order_by(Conversation.id.desc()).limit(limit))).all()
    return {"items": [{
        "conversation_id": c.conversation_id, "channel": c.channel,
        "status": c.status, "messages": n,
        "started_at": c.started_at.isoformat(),
        "last_message_at": c.last_message_at.isoformat() if c.last_message_at else None,
    } for c, n in rows]}


kb_ext = APIRouter(prefix="/kb", tags=["kb"])


@kb_ext.get("/documents", summary="知识库文档列表",
            description="列出生效中的文档（标题/分类/状态/分块数）")
async def list_documents(db: DbSession, user: CurrentUser) -> dict:
    rows = (await db.execute(
        select(KbDocument).where(KbDocument.status == "effective")
        .order_by(KbDocument.id.desc()))).scalars().all()
    return {"items": [{
        "doc_no": d.doc_no, "title": d.title, "category": d.category,
        "status": d.status, "visibility": d.visibility,
        "chunk_count": d.chunk_count, "version": d.version,
    } for d in rows]}


admin_ext = APIRouter(prefix="/admin", tags=["admin"])


@admin_ext.get("/users", summary="用户列表",
               description="用户与角色（系统管理页；需 audit:read）",
               dependencies=[Depends(require_perm(PERM_AUDIT_READ))])
async def list_users(db: DbSession) -> dict:
    rows = (await db.execute(
        select(User, Role.code)
        .outerjoin(UserRole, UserRole.user_id == User.id)
        .outerjoin(Role, Role.id == UserRole.role_id)
        .order_by(User.id))).all()
    users: dict[int, dict] = {}
    for u, role in rows:
        entry = users.setdefault(u.id, {
            "user_no": u.user_no, "phone": u.phone, "nickname": u.nickname,
            "status": u.status, "roles": [],
        })
        if role:
            entry["roles"].append(role)
    return {"items": list(users.values())}


stats_ext = APIRouter(tags=["stats"])


@stats_ext.get("/admin/audit", summary="审计日志(分页)",
               description="倒序分页审计记录（需 audit:read）")
async def audit_paged(db: DbSession, _: object = None,
                      limit: int = Query(default=20, le=100),
                      offset: int = Query(default=0, ge=0)) -> dict:
    from smartsvc.models import AuditLog

    total = (await db.scalar(select(func.count(AuditLog.id)))) or 0
    rows = (await db.execute(
        select(AuditLog).order_by(AuditLog.id.desc()).limit(limit).offset(offset))).scalars().all()
    return {"total": total, "items": [{
        "action": a.action, "resource_type": a.resource_type,
        "resource_id": a.resource_id, "result": a.result,
        "at": a.created_at.isoformat(),
    } for a in rows]}
