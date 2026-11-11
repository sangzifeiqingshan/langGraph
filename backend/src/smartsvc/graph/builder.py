"""主图装配（03 §2.4）：supervisor 三节点 → 条件路由 → 售后子图 / fallback → response。"""
from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from smartsvc.config import get_settings
from smartsvc.graph.checkpoint import get_checkpointer
from smartsvc.graph.nodes.basic import (
    bootstrap,
    fallback,
    intent_router,
    response,
    route_dispatch,
)
from smartsvc.graph.nodes.wrapper import counted
from smartsvc.graph.routing import route_after_supervisor
from smartsvc.graph.state import ServiceState
from smartsvc.graph.subgraphs.aftersales import build_aftersales_subgraph

_graph: Any = None


def build_main_graph(compile_graph: bool = True):
    sub = build_aftersales_subgraph()
    g = StateGraph(ServiceState)
    g.add_node("bootstrap", counted("bootstrap", bootstrap))
    g.add_node("intent_router", counted("intent_router", intent_router))
    g.add_node("route_dispatch", counted("route_dispatch", route_dispatch))
    g.add_node("aftersales", sub)
    g.add_node("fallback", counted("fallback", fallback))
    g.add_node("response", counted("response", response))

    g.add_edge(START, "bootstrap")
    g.add_edge("bootstrap", "intent_router")
    g.add_edge("intent_router", "route_dispatch")
    g.add_conditional_edges("route_dispatch", route_after_supervisor,
                            {"aftersales": "aftersales", "fallback": "fallback",
                             "kb": "response", "human": "response"})
    g.add_edge("aftersales", "response")
    g.add_edge("fallback", END)
    g.add_edge("response", END)
    return g.compile() if compile_graph else g


async def get_graph() -> Any:
    """编译并缓存（带 Checkpointer）。"""
    global _graph
    if _graph is None:
        g = build_main_graph(compile_graph=False)
        _graph = g.compile(checkpointer=await get_checkpointer())
    return _graph


async def reset_graph() -> None:
    global _graph
    _graph = None


def graph_config(thread_id: str) -> dict[str, Any]:
    s = get_settings()
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": s.recursion_limit,
        "run_name": f"turn:{thread_id[:12]}",
    }
