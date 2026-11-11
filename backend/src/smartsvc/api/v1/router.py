"""v1 路由聚合。"""
from __future__ import annotations

from fastapi import APIRouter

from smartsvc.api.v1 import (
    admin,
    aftersales,
    agent,
    approvals,
    auth,
    chat,
    extensions,
    kb,
    kb_admin,
    orders,
    stats,
    tickets,
)

api_router = APIRouter()
for r in (auth.router, orders.router, aftersales.router, approvals.router,
          chat.router, admin.router, agent.router, kb.router, tickets.router, kb_admin.router,
          stats.router, extensions.orders_ext, extensions.chat_ext,
          extensions.kb_ext, extensions.admin_ext, extensions.stats_ext):
    api_router.include_router(r)
