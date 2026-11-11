"""条件路由与循环保护（03 §8、§9）。纯函数，无 IO。"""
from __future__ import annotations

from smartsvc.constants import MAX_SAME_ROUTE, MAX_STEPS
from smartsvc.graph.state import ServiceState


def budget_exceeded(state: ServiceState) -> bool:
    return int(state.get("step_count", 0)) >= MAX_STEPS


def loop_detected(route_history: list[str]) -> bool:
    if len(route_history) < MAX_SAME_ROUTE:
        return False
    tail = route_history[-MAX_SAME_ROUTE:]
    return len(set(tail)) == 1


def route_after_supervisor(state: ServiceState) -> str:
    """主图出口：预算/循环优先，其次按 route 分发。

    kb / human 直达 response（RAG 问答与转人工话术在 response 节点生成）。
    """
    if budget_exceeded(state) or loop_detected(list(state.get("route_history", []))):
        return "fallback"
    route = state.get("route", "fallback")
    if route in ("aftersales", "kb", "human", "fallback"):
        return route
    return "fallback"


def route_after_create(state: ServiceState) -> str:
    """建单后：拒绝直接回话；需审批进入中断；自动通过直接执行。"""
    decision = state.get("decision") or {}
    if decision.get("result") == "reject":
        return "response"
    if decision.get("needs_approval"):
        return "approval_gate"
    return "execute"


def route_after_approval(state: ServiceState) -> str:
    approval = state.get("approval") or {}
    if approval.get("status") == "approved":
        return "revalidate"
    return "response"
