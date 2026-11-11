"""11 个工具的真实实现（工具薄、服务厚：这里只做参数适配与转发）。"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from smartsvc.domain.aftersales import service as as_service
from smartsvc.domain.refund.service import execute_refund
from smartsvc.infra.db.session import get_sessionmaker, session_scope
from smartsvc.mcp_client.gateway import ToolContext, register
from smartsvc.models import (
    KbChunk,
    KbDocument,
    Order,
    OrderItem,
    Payment,
    Shipment,
    ShipmentEvent,
    TicketEvent,
    User,
)


# ---------------- 订单（只读） ----------------
@register("order.get_order")
async def get_order(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        order = await s.scalar(select(Order).where(Order.order_no == args["order_no"]))
        if order is None or order.user_id != ctx.user_id:
            raise PermissionError("ORDER_NOT_FOUND_OR_FORBIDDEN")
        items = (await s.execute(select(OrderItem).where(OrderItem.order_id == order.id))
                 ).scalars().all()
        return {"order_no": order.order_no, "status": order.status, "version": order.version,
                "paid_amount": str(order.paid_amount),
                "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
                "items": [{"order_item_id": i.id, "quantity": i.quantity,
                           "item_paid_amount": str(i.item_paid_amount),
                           "shipping_share": str(i.shipping_share),
                           "refunded_amount": str(i.refunded_amount),
                           "version": i.version} for i in items]}


@register("order.list_orders")
async def list_orders(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        rows = (await s.execute(select(Order).where(Order.user_id == ctx.user_id)
                                .order_by(Order.id.desc()).limit(int(args.get("limit", 10)))
                                )).scalars().all()
        return {"items": [{"order_no": o.order_no, "status": o.status,
                           "paid_amount": str(o.paid_amount),
                           "placed_at": o.placed_at.isoformat()} for o in rows]}


@register("order.get_payment")
async def get_payment(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        order = await s.scalar(select(Order).where(Order.order_no == args["order_no"]))
        if order is None:
            raise PermissionError("ORDER_NOT_FOUND")
        pay = (await s.execute(select(Payment).where(Payment.order_id == order.id))
               ).scalars().all()
        return {"items": [{"payment_no": p.payment_no, "channel": p.channel,
                           "amount": str(p.amount), "status": p.status} for p in pay]}


@register("order.get_shipment")
async def get_shipment(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        order = await s.scalar(select(Order).where(Order.order_no == args["order_no"]))
        if order is None:
            raise PermissionError("ORDER_NOT_FOUND")
        sh = (await s.execute(select(Shipment).where(Shipment.order_id == order.id))
              ).scalars().all()
        out = []
        for x in sh:
            ev = (await s.execute(select(ShipmentEvent).where(
                ShipmentEvent.shipment_id == x.id).order_by(ShipmentEvent.id))).scalars().all()
            out.append({"shipment_no": x.shipment_no, "carrier": x.carrier,
                        "status": x.status, "tracking_no": x.tracking_no,
                        "events": [{"at": e.event_time.isoformat(), "status": e.status,
                                    "desc": e.description} for e in ev]})
        return {"items": out}


# ---------------- 售后 ----------------
@register("aftersales.get_status")
async def get_status(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        req, ticket = await as_service.get_request(s, args["request_no"])
        return {"request_no": req.request_no, "status": req.status, "type": req.type,
                "amount": str(req.approved_amount or req.applied_amount),
                "ticket_status": ticket.status if ticket else None}


@register("aftersales.create_request")
async def create_request(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        user = await s.get(User, ctx.user_id)
        res = await as_service.create_request(
            s, user=user, order_no=args["order_no"], as_type=args.get("type", "refund_only"),
            reason_code=args.get("reason_code", "no_reason"),
            scope=args.get("scope", "item"), quantity=int(args.get("quantity", 1)),
            order_item_id=args.get("order_item_id"),
            responsibility=args.get("responsibility", "buyer"),
            is_quality_issue=bool(args.get("is_quality_issue")),
            conversation_id=args.get("conversation_id", "tool"),
        )
        return {"request_no": res.request_no, "result": res.result,
                "amount": str(res.amount), "tier": res.tier,
                "approval_id": res.approval_id, "request_id": res.request_id,
                "reason_codes": res.reason_codes}


@register("aftersales.request_intercept")
async def request_intercept(ctx: ToolContext, args: dict) -> dict:
    """MVP：创建拦截待办并转人工（P1 接物流平台）。"""
    async with session_scope() as s:
        req, ticket = await as_service.get_request(s, args["request_no"])
        if ticket is not None:
            ticket.status = "waiting_intercept"
            s.add(TicketEvent(ticket_id=ticket.id, from_status=None,
                              to_status="waiting_intercept", operator_type="system",
                              remark="在途退款需拦截物流，已转人工确认"))
        return {"request_no": req.request_no, "intercept": "pending",
                "note": "MVP 由人工确认拦截结果"}


@register("aftersales.execute_refund")
async def execute_refund_tool(ctx: ToolContext, args: dict) -> dict:
    return await execute_refund(
        session_factory=get_sessionmaker(), request_id=int(args["request_id"]),
        approval_id=args.get("approval_id"), run_id=ctx.run_id or "tool",
        amount=Decimal(str(args["amount"])),
    )


@register("aftersales.sync_ticket")
async def sync_ticket(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        req, ticket = await as_service.get_request(s, args["request_no"])
        if ticket is None:
            raise ValueError("TICKET_NOT_FOUND")
        prev, target = ticket.status, args["status"]
        ticket.status = target
        s.add(TicketEvent(ticket_id=ticket.id, from_status=prev, to_status=target,
                          operator_type="system", remark=args.get("remark", "")))
        return {"request_no": req.request_no, "from": prev, "to": target}


# ---------------- 知识库 ----------------
@register("kb.search")
async def kb_search(ctx: ToolContext, args: dict) -> dict:
    """MVP 检索：SQLite 下的关键词匹配 + 简单打分。

    诚实边界：**没有向量检索、没有 Rerank**；PG 侧应换 `tsvector` + 向量库。
    阈值不预设"最佳"，按命中数返回，交由上层判断证据是否充分。
    """
    q = (args.get("query") or "").strip()
    top_k = int(args.get("top_k", 5))
    if not q:
        return {"items": [], "degraded": "empty_query"}
    async with session_scope() as s:
        # D-26：查不到时返回空，**不得**退化成任意文档——
        # 不相关的"知识"比没有知识更危险（03 §17.2 允许有依据地不知道）
        rows = (await s.execute(
            select(KbChunk, KbDocument).join(KbDocument, KbDocument.id == KbChunk.doc_id)
            .where(KbDocument.status == "effective", KbChunk.content.contains(q[:20]))
            .limit(top_k))).all()
        out = {"items": [{"doc_no": d.doc_no, "title": d.title,
                          "snippet": c.content[:120], "chunk_no": c.chunk_no}
                         for c, d in rows],
               "retrieval": "keyword_like", "rerank": False}
        if not rows:
            out["degraded"] = "no_match"    # D-26：如实告知无命中，不伪造检索结果
        return out


@register("kb.get_document")
async def kb_get_document(ctx: ToolContext, args: dict) -> dict:
    async with session_scope() as s:
        doc = await s.scalar(select(KbDocument).where(
            KbDocument.doc_no == args["doc_no"], KbDocument.status == "effective"))
        if doc is None:
            raise LookupError("DOC_NOT_FOUND")
        chunks = (await s.execute(select(KbChunk).where(KbChunk.doc_id == doc.id)
                                  .order_by(KbChunk.chunk_no))).scalars().all()
        return {"doc_no": doc.doc_no, "title": doc.title, "version": doc.version,
                "content": "\n".join(c.content for c in chunks)}
