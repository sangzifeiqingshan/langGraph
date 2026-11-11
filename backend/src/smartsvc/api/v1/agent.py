"""Agent 图入口：真实 LangGraph 运行（含 interrupt 中断）。"""
from __future__ import annotations

import uuid
from datetime import UTC

from fastapi import APIRouter
from sqlalchemy import select

from smartsvc.api.deps import CurrentUser, DbSession
from smartsvc.graph.builder import get_graph, graph_config
from smartsvc.graph.checkpoint import checkpointer_mode
from smartsvc.graph.state import new_state
from smartsvc.infra import metrics
from smartsvc.infra.db.session import thread_lock
from smartsvc.models import AfterSalesRequest, AgentRun, Conversation
from smartsvc.schemas.agent import RunIn

router = APIRouter(prefix="/agent", tags=["agent"])


def _interrupted(out: dict) -> dict | None:
    intr = out.get("__interrupt__")
    if not intr:
        return None
    first = intr[0]
    payload = getattr(first, "value", None)
    if payload is None and isinstance(first, tuple) and len(first) > 1:
        payload = first[1]
    return payload if isinstance(payload, dict) else {}


@router.post("/aftersales", summary="售后 Agent 入口",
             description="运行 LangGraph 售后子图；需人工审批时返回 status=interrupted 与 interrupt 载荷")
async def run_aftersales(payload: RunIn, db: DbSession, user: CurrentUser) -> dict:
    # 03 §14.1：thread_id 恒等于 str(conversation_id)，而 conversation_id 是 UUID(36)
    # 早期写成 "as-<uuid>"（39 字符）在 SQLite 下不报错，PG 会因 varchar(36) 直接拒绝
    thread_id = payload.conversation_id or str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    state = new_state(
        thread_id=thread_id, run_id=run_id, user_id=user.id, user_role="customer",
        user_input=payload.message or f"我要对订单 {payload.order_no} 申请售后",
        order_no=payload.order_no, as_type=payload.type, reason_code=payload.reason_code,
        scope=payload.scope, quantity=payload.quantity,
        order_item_id=payload.order_item_id, conversation_id=thread_id,
    )
    # 图 thread 是字符串键，agent_runs.conversation_id 是 BIGINT 外键：
    # 必须先把 thread 映射成 conversations 行，否则 PG 会直接拒绝（SQLite 曾静默放行）
    conv = await db.scalar(select(Conversation).where(
        Conversation.conversation_id == thread_id))
    if conv is None:
        conv = Conversation(conversation_id=thread_id, user_id=user.id, channel="web",
                            status="active")
        db.add(conv)
        await db.flush()

    db.add(AgentRun(run_id=run_id, conversation_id=conv.id, trace_id=run_id,
                    trigger_type="user_message", status="running"))
    # 必须先提交：不能把事务开着跑图（图内部会用自己的会话写业务表）。
    # SQLite 下单写者会立刻 "database is locked"，PG 靠 MVCC 侥幸不报错但同样是坏实践。
    await db.commit()

    graph = await get_graph()
    # 同一 thread 串行化（03 §20.8）：PG 上是会话级 advisory lock，SQLite 退化为进程锁
    async with thread_lock(thread_id):
        metrics.inc("smartsvc_graph_runs_total", status="running")
        out = await graph.ainvoke(state, config=graph_config(thread_id))

    from datetime import datetime

    row = await db.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
    if row is not None:
        interrupted = bool(out.get("__interrupt__"))
        row.status = "interrupted" if interrupted else (
            "escalated" if out.get("errors") else "succeeded")
        row.step_count = int(out.get("step_count") or 0)
        row.route = (out.get("route") or None)
        row.ended_at = datetime.now(UTC)
        row.error_code = (out.get("errors") or [{}])[0].get("code") if out.get("errors") else None
        await db.commit()

    pending = _interrupted(out) or {}
    # 中断发生在子图内部时，父图尚未合并子图写入，故以 interrupt 载荷为准
    request_no = out.get("request_no") or pending.get("request_no")
    approval_id = out.get("approval_id") or pending.get("approval_id")
    request = None
    if request_no:
        request = await db.scalar(select(AfterSalesRequest).where(
            AfterSalesRequest.request_no == request_no))
    return {
        "status": "interrupted" if pending else "completed",
        "thread_id": thread_id,
        "run_id": run_id,
        "request_no": request_no,
        "approval_id": approval_id,
        "interrupt": pending or None,
        "final_answer": out.get("final_answer"),
        "steps": out.get("step_count"),
        "errors": out.get("errors", []),
        "degraded": out.get("degraded", []),
        "checkpointer": checkpointer_mode(),
        "request_status": request.status if request else None,
    }
