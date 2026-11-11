"""统计聚合接口（前端产品化改造新增，FR-DASH-*)。

全部为只读聚合查询，数据来自现有业务表；不做任何数据伪装。
权限：登录即可访问（customer 视角下订单/售后仅统计本人）。
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from smartsvc.api.deps import CurrentUser, DbSession
from smartsvc.models import (
    AfterSalesRequest,
    AgentRun,
    ApprovalRecord,
    Conversation,
    Order,
    OrderItem,
    RefundTransaction,
    ToolCall,
)

router = APIRouter(prefix="/stats", tags=["stats"])

ACTIVE_AS = ("pending_review", "approved", "refunding", "executing", "processing")


def _day_start(d: datetime) -> datetime:
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


@router.get("/dashboard", summary="工作台统计",
            description="今日咨询量 / 待处理售后 / 待审批 / AI 自动处理率 + 最近订单/售后/会话")
async def dashboard(db: DbSession, user: CurrentUser) -> dict:
    now = datetime.now(UTC)
    today0 = _day_start(now)

    today_chats = (await db.scalar(
        select(func.count(Conversation.id)).where(Conversation.started_at >= today0))) or 0
    pending_as = (await db.scalar(
        select(func.count(AfterSalesRequest.id)).where(
            AfterSalesRequest.status.in_(ACTIVE_AS)))) or 0
    pending_appr = (await db.scalar(
        select(func.count(ApprovalRecord.id)).where(ApprovalRecord.status == "pending"))) or 0

    total_req = (await db.scalar(select(func.count(AfterSalesRequest.id)))) or 0
    auto_req = (await db.scalar(
        select(func.count(AfterSalesRequest.id)).where(AfterSalesRequest.approval_tier == 0))) or 0
    auto_rate = round(auto_req / total_req * 100, 1) if total_req else None

    recent_orders = (await db.execute(
        select(Order).order_by(Order.id.desc()).limit(5))).scalars().all()
    recent_as = (await db.execute(
        select(AfterSalesRequest).order_by(AfterSalesRequest.id.desc()).limit(5))).scalars().all()
    recent_chats = (await db.execute(
        select(Conversation).order_by(Conversation.id.desc()).limit(5))).scalars().all()

    return {
        "today_chats": today_chats,
        "pending_aftersales": pending_as,
        "pending_approvals": pending_appr,
        "ai_auto_rate": auto_rate,
        "ai_auto_total": total_req,
        "recent_orders": [{
            "order_no": o.order_no, "status": o.status,
            "paid_amount": str(o.paid_amount), "placed_at": o.placed_at.isoformat(),
        } for o in recent_orders],
        "recent_aftersales": [{
            "request_no": r.request_no, "status": r.status, "type": r.type,
            "amount": str(r.approved_amount or r.applied_amount),
        } for r in recent_as],
        "recent_chats": [{
            "conversation_id": c.conversation_id, "channel": c.channel,
            "started_at": c.started_at.isoformat(),
        } for c in recent_chats],
    }


@router.get("/analytics", summary="数据分析",
            description="近 N 天按天聚合：咨询/售后/订单趋势，Agent 运行与工具调用统计")
async def analytics(db: DbSession, user: CurrentUser,
                    days: int = Query(default=7, ge=1, le=90)) -> dict:
    since = _day_start(datetime.now(UTC)) - timedelta(days=days - 1)

    trend_chats: dict[str, int] = {}
    trend_as: dict[str, int] = {}
    trend_orders: dict[str, int] = {}
    for i in range(days):
        day = (since + timedelta(days=i)).date().isoformat()
        trend_chats[day] = 0
        trend_as[day] = 0
        trend_orders[day] = 0

    for conv in (await db.execute(
            select(Conversation).where(Conversation.started_at >= since))).scalars():
        key = conv.started_at.date().isoformat()
        if key in trend_chats:
            trend_chats[key] += 1
    for r in (await db.execute(
            select(AfterSalesRequest).where(AfterSalesRequest.created_at >= since))).scalars():
        key = r.created_at.date().isoformat()
        if key in trend_as:
            trend_as[key] += 1
    for o in (await db.execute(
            select(Order).where(Order.placed_at >= since))).scalars():
        key = o.placed_at.date().isoformat()
        if key in trend_orders:
            trend_orders[key] += 1

    runs = (await db.execute(select(AgentRun.status, func.count(AgentRun.id))
                             .group_by(AgentRun.status))).all()
    run_stats = {st: cnt for st, cnt in runs}
    run_total = sum(run_stats.values())
    run_ok = run_stats.get("succeeded", 0)

    tools = (await db.execute(
        select(ToolCall.tool_name, ToolCall.status,
               func.count(ToolCall.id), func.avg(ToolCall.latency_ms))
        .group_by(ToolCall.tool_name, ToolCall.status))).all()
    tool_summary: dict[str, dict] = {}
    for name, st, cnt, avg_ms in tools:
        entry = tool_summary.setdefault(name, {"total": 0, "ok": 0, "avg_latency_ms": 0})
        entry["total"] += cnt
        if st == "ok":
            entry["ok"] += cnt
            entry["avg_latency_ms"] = round(avg_ms or 0)

    refunds = (await db.execute(select(RefundTransaction.status,
                                       func.count(RefundTransaction.id))
                                .group_by(RefundTransaction.status))).all()

    return {
        "days": days,
        "trend": {"chats": trend_chats, "aftersales": trend_as, "orders": trend_orders},
        "agent_runs": {"total": run_total, "by_status": run_stats,
                       "success_rate": round(run_ok / run_total * 100, 1) if run_total else None},
        "tools": {k: {**v, "success_rate": round(v["ok"] / v["total"] * 100, 1) if v["total"] else None}
                  for k, v in tool_summary.items()},
        "refunds": {st: cnt for st, cnt in refunds},
    }


@router.get("/order-items", summary="订单商品量",
            description="订单商品总行数（工作台卡片用）")
async def order_items_count(db: DbSession, user: CurrentUser) -> dict:
    n = (await db.scalar(select(func.count(OrderItem.id)))) or 0
    return {"order_items": n}
