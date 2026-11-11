"""售后子图（03 §5.5）：快照 → 建单 → 审批中断 → 重校验 → 执行。

中断语义严格按 §12.3：interrupt() 之前只做只读或已提交的建单，
恢复后**重新读数据库**判断审批状态，不信任 resume 传入的 payload。
"""
from __future__ import annotations

from langgraph.graph import END, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from smartsvc.domain.aftersales import service as as_service
from smartsvc.graph.routing import route_after_approval, route_after_create
from smartsvc.graph.state import ServiceState
from smartsvc.infra.db.session import session_scope
from smartsvc.mcp_client.gateway import ToolContext
from smartsvc.mcp_client.gateway import call as tool_call
from smartsvc.models import ApprovalRecord, Order, OrderItem, User


async def load_order_snapshot(state: ServiceState) -> dict:
    """订单快照唯一入口（P0-02）：经 `order.get_order` 工具只读一次，写 State。"""
    ctx = ToolContext(user_id=int(state["user_id"]),
                      identity=state.get("execution_identity", "user_session"),
                      run_id=state.get("run_id", ""))
    snap = await tool_call("order.get_order", {"order_no": state["order_no"]}, ctx)
    return {"order_snapshot": snap, "snapshot_version": snap["version"]}


async def intake(state: ServiceState) -> dict:
    """槽位补全：缺订单号/类型时直接给追问，不进入建单。"""
    slots = {"order_no": state.get("order_no"), "as_type": state.get("as_type"),
             "order_item_id": state.get("order_item_id"),
             "quantity": state.get("quantity") or 1}
    missing = [k for k in ("order_no", "as_type") if not slots[k]]
    if missing:
        return {"decision": {"result": "reject", "reason_codes": missing,
                             "note": "缺少必要信息"}, "route_history": ["intake"]}
    return {"route_history": ["intake"]}


async def create_request(state: ServiceState) -> dict:
    async with session_scope() as s:
        user = await s.get(User, int(state["user_id"]))
        res = await as_service.create_request(
            s, user=user, order_no=state["order_no"], as_type=state["as_type"],
            reason_code=state.get("reason_code", "no_reason"),
            scope=state.get("scope", "item"), quantity=state.get("quantity", 1),
            order_item_id=state.get("order_item_id"),
            responsibility="merchant" if state.get("reason_code") == "quality" else "buyer",
            is_quality_issue=state.get("reason_code") in ("quality", "damaged"),
            conversation_id=state.get("thread_id", "graph"),
        )
    decision = {
        "result": res.result, "amount": str(res.amount), "tier": res.tier,
        "needs_approval": res.result == "manual",
        "reason_codes": res.reason_codes, "note": "；".join(res.notes),
        "requires_intercept": res.requires_intercept,
    }
    return {"request_no": res.request_no, "request_id": res.request_id,
            "decision": decision, "approval_id": res.approval_id,
            "route_history": ["create"]}


async def approval_gate(state: ServiceState) -> dict:
    """审批中断点。⚠️ interrupt 之前不得有副作用（本节点只读 State）。"""
    decision = state.get("decision") or {}
    if not decision.get("needs_approval"):
        return {"execution_identity": "system_approved",
                "approval": {"status": "approved", "auto": True}}

    payload = {
        "approval_id": state.get("approval_id"),
        "request_no": state.get("request_no"),
        "amount": decision.get("amount"),
        "tier": decision.get("tier"),
        "order_no": state.get("order_no"),
    }
    interrupt(payload)      # ← 挂起点；resume 时本节点从头重跑

    # 恢复后：以数据库为准，避免重放期间审批被改
    async with session_scope() as s:
        rec = await s.get(ApprovalRecord, int(state["approval_id"]))
        status = rec.status if rec else "cancelled"
    return {"execution_identity": "system_approved",
            "approval": {"status": status, "approval_id": state.get("approval_id")}}


async def revalidate_snapshot(state: ServiceState) -> dict:
    """快照重校验（P1-04）：订单/明细版本 + 已退金额。"""
    async with session_scope() as s:
        order = await s.scalar(select(Order).where(Order.order_no == state["order_no"]))
        if order is None:
            return {"errors": [{"code": "ORDER_MISSING"}]}
        items = (await s.execute(select(OrderItem).where(OrderItem.order_id == order.id))
                 ).scalars().all()
        snap_items = {i["order_item_id"]: i for i in (state.get("order_snapshot") or {}).get("items", [])}
        problems = []
        if order.version != state.get("snapshot_version"):
            problems.append("order_changed")
        for it in items:
            prev = snap_items.get(it.id)
            if prev and str(prev["refunded_amount"]) != str(it.refunded_amount):
                problems.append(f"item_refund_moved:{it.id}")
    if problems:
        return {"errors": [{"code": "SNAPSHOT_STALE", "detail": problems}]}
    return {"snapshot_version": order.version}


async def execute(state: ServiceState) -> dict:
    decision = state.get("decision") or {}
    if decision.get("result") != "pass" and not decision.get("needs_approval"):
        return {}
    request_id = state.get("request_id")
    if request_id is None:
        return {"errors": [{"code": "REQUEST_MISSING"}]}

    approval_id = None if (state.get("approval") or {}).get("auto") else state.get("approval_id")
    ctx = ToolContext(user_id=int(state["user_id"]), identity="system_approved",
                      run_id=state.get("run_id", ""))
    res = await tool_call("aftersales.execute_refund",
                          {"request_id": request_id, "approval_id": approval_id,
                           "amount": decision.get("amount") or "0"}, ctx)
    return {"executed_ops": [{"op": "refund", "status": res.get("status"),
                              "refund_no": res.get("refund_no")}],
            "route_history": ["execute"]}


def build_aftersales_subgraph():
    g = StateGraph(ServiceState)
    g.add_node("load_order_snapshot", load_order_snapshot)
    g.add_node("intake", intake)
    g.add_node("create_request", create_request)
    g.add_node("approval_gate", approval_gate)
    g.add_node("revalidate_snapshot", revalidate_snapshot)
    g.add_node("execute", execute)

    g.set_entry_point("load_order_snapshot")
    g.add_edge("load_order_snapshot", "intake")
    g.add_conditional_edges("intake", route_after_create,
                            {"response": END, "approval_gate": "create_request",
                             "execute": "create_request"})
    g.add_conditional_edges("create_request", route_after_create,
                            {"response": END, "approval_gate": "approval_gate",
                             "execute": "execute"})
    g.add_conditional_edges("approval_gate", route_after_approval,
                            {"revalidate": "revalidate_snapshot", "response": END})
    g.add_edge("revalidate_snapshot", "execute")
    g.add_edge("execute", END)
    return g.compile()
