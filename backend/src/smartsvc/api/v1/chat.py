"""对话与 SSE 流式接口（02 §6.2 事件协议）。

LLM 未配置时降级为模板/业务直出（03 §17.3 允许的降级路径），
不伪造模型输出，响应中标注 degraded 原因。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of
from smartsvc.api.errors import NotFoundError, PermissionDenied
from smartsvc.config import get_settings
from smartsvc.constants import PERM_ORDER_READ_ANY
from smartsvc.graph.builder import get_graph, graph_config
from smartsvc.graph.state import new_state
from smartsvc.infra import metrics
from smartsvc.infra.db.session import thread_lock
from smartsvc.models import Conversation, Message, Order, OrderItem, SupportTicket
from smartsvc.schemas.chat import ChatIn

router = APIRouter(prefix="/chat", tags=["chat"])
ORDER_NO_RE = re.compile(r"ORD\d{10,20}")

HELP = (
    "您可以直接告诉我想做什么，例如：\n"
    "· 查询订单：发送订单号（ORD 开头）\n"
    "· 申请售后：说明商品问题和期望（退款/退货/换货/维修）\n"
    "· 政策咨询：例如「七天无理由怎么算」"
)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _answer(db, user, text: str) -> tuple[str, list[str], str]:
    """返回 (答复文本, 引用, 路由名)。规则优先，与 03 §4.2 的规则路由一致。"""
    m = ORDER_NO_RE.search(text)
    if m:
        order = await db.scalar(select(Order).where(Order.order_no == m.group(0)))
        # 归属校验：非本人订单需 order:read:any（客服/主管可代查，D-34）
        if order is not None and order.user_id != user.id:
            perms = await permissions_of(db, user)
            if PERM_ORDER_READ_ANY not in perms:
                order = None
        if order is None:
            return ("没有查到该订单，请确认订单号是否正确。", [], "order")
        items = (await db.execute(select(OrderItem).where(OrderItem.order_id == order.id))
                 ).scalars().all()
        lines = "\n".join(
            f"· {i.product_title_snapshot} × {i.quantity}，实付 {i.item_paid_amount}"
            for i in items) or "（无明细）"
        return (f"订单 {order.order_no} 当前状态：{order.status}。\n商品明细：\n{lines}",
                [], "order")
    if any(k in text for k in ("退", "换", "修", "坏", "不对")):
        return ("可以为您受理售后。请提供订单号，并说明：期望方式（仅退款/退货退款/换货/维修）、"
                "商品问题、是否已收到货。我会先按规则校验资格，再决定是否需要人工审批。",
                [], "aftersales")
    if any(k in text for k in ("七天", "退货", "政策", "保修")):
        return ("政策说明（未接入知识库时以模板应答）：无理由退货为签收后 7 天内且商品完好；"
                "质量问题 15 天内可退换、1 年内可维修；定制/生鲜/已激活数字商品不适用无理由退货。"
                "具体以您的订单实际状态为准。", [], "knowledge")
    return (HELP, [], "fallback")


@router.post("/stream", summary="SSE 流式对话",
             description="事件序列：meta → node(running) → node(done) → token* → citation? → done。\n先跑真实 LangGraph（thread=conversation_id），图 fallback/失败时规则接管。\n同一 client_msg_id 重发返回 duplicate JSON（非 SSE）。")
async def stream(payload: ChatIn, db: DbSession, user: CurrentUser):
    settings = get_settings()

    conv = None
    if payload.conversation_id:
        conv = await db.scalar(select(Conversation).where(
            Conversation.conversation_id == payload.conversation_id,
            Conversation.user_id == user.id))
    if conv is None:
        conv = Conversation(conversation_id=str(uuid.uuid4()), user_id=user.id,
                            channel="web", status="active",
                            started_at=datetime.now(UTC),
                            last_message_at=datetime.now(UTC))
        db.add(conv)
        await db.flush()
    run_id = str(uuid.uuid4())
    trace_id = uuid.uuid4().hex
    cid = conv.conversation_id

    if payload.client_msg_id:
        # 幂等前置判断（唯一索引仍是最终防线，见 04 §4.4）
        dup = await db.scalar(select(Message.id).where(
            Message.conversation_id == conv.id,
            Message.client_msg_id == payload.client_msg_id))
        if dup is not None:
            return {"duplicate": True, "conversation_id": cid}
    db.add(Message(conversation_id=conv.id, role="user", content=payload.message,
                   client_msg_id=payload.client_msg_id, run_id=run_id))
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return {"duplicate": True, "conversation_id": cid}
    await db.commit()
    # P0-2 事务边界（D-33）：到此为止 db 事务已提交。图内部会用自己的会话写业务表，
    # chat 的会话绝不能带着未提交事务跑图（SQLite 单写者会立刻 database is locked）。
    # 助手消息在 gen() 内图跑完后以新事务落库。

    # P0-3：SSE 首字节优化——meta 事件先发出（<500ms），图计算在流内进行（方案 A）。
    # 人工接管中（conv.status=human）→ AI 静默：只提示等待人工回复，不跑图。
    human_mode = conv.status == "agent_takeover"

    async def gen():
        yield _sse("meta", {"run_id": run_id, "thread_id": cid, "trace_id": trace_id})
        if human_mode:
            yield _sse("node", {"node": "human_takeover", "status": "done",
                                "route": "human"})
            text = ("您的问题已转人工客服处理中，AI 暂停自动回复。"
                    "人工客服会直接在本会话回复您。")
            route = "human"
            yield _sse("token", {"delta": text})
            yield _sse("done", {"run_id": run_id, "conversation_id": cid,
                                "usage": {"input_tokens": 0, "output_tokens": 0}})
            return

        yield _sse("node", {"node": "supervisor.route_dispatch", "status": "running"})

        # P1-4 步骤 A：先跑真实 LangGraph；fallback / 失败时回落规则函数 _answer。
        # thread_id == str(conv.conversation_id)（36 字符 UUID，03 §14.1）
        graph_route: str | None = None
        degraded: list[str] = []
        text, route, citations = "", None, []
        try:
            graph = await get_graph()
            state = new_state(thread_id=str(conv.conversation_id), run_id=run_id,
                              user_id=user.id, user_input=payload.message,
                              conversation_id=str(conv.conversation_id))
            async with thread_lock(str(conv.conversation_id)):
                metrics.inc("smartsvc_graph_runs_total", status="running")
                out = await graph.ainvoke(state,
                                          config=graph_config(str(conv.conversation_id)))
            graph_route = out.get("route")
            text = out.get("final_answer") or ""
            degraded = list(out.get("degraded") or [])
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception(
                "graph run failed for conv %s, falling back to rules", conv.conversation_id)

        # 图 fallback（无业务能力）或图失败 → 规则接管（订单查询/政策/引导）
        if graph_route in ("fallback", None) or not text:
            text2, citations, rule_route = await _answer(db, user, payload.message)
            route = rule_route if graph_route in ("fallback", None) else graph_route
            text = text2 or text
        else:
            route = graph_route
            citations = list(out.get("citations") or [])

        yield _sse("node", {"node": "supervisor.route_dispatch", "status": "done",
                            "route": route, "graph_route": graph_route})

        # 转人工（route=human）：建客服工单 + 会话进入人工模式 + AI 停止自动回复
        ticket_no = None
        if route == "human":
            ticket_no = ("TK" + datetime.now(UTC).strftime("%Y%m%d")
                         + "-" + uuid.uuid4().hex[:6].upper())
            db.add(SupportTicket(
                ticket_no=ticket_no, customer_id=user.id,
                conversation_id=str(conv.conversation_id),
                title=payload.message[:80], description=payload.message,
                priority="normal", status="new"))
            conv.status = "agent_takeover"
            yield _sse("ticket", {"ticket_no": ticket_no,
                                  "status": "new", "mode": "human"})

        db.add(Message(conversation_id=conv.id, role="assistant", content=text,
                       run_id=run_id, meta={"route": route, "graph_route": graph_route,
                                            "citations": citations}))
        conv.last_message_at = datetime.now(UTC)
        await db.commit()

        for i in range(0, len(text), 12):
            yield _sse("token", {"delta": text[i:i + 12]})
            await asyncio.sleep(0)
        if citations:
            for c in citations:
                yield _sse("citation", c)
        if not settings.llm_api_key or "llm_unavailable" in degraded:
            yield _sse("meta", {"degraded": "llm_unavailable", "mode": "template"})
        yield _sse("done", {"run_id": run_id, "conversation_id": cid,
                            "usage": {"input_tokens": 0, "output_tokens": 0}})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@router.get("/conversations/{conversation_id}/messages", summary="会话历史")
async def messages(conversation_id: str, db: DbSession, user: CurrentUser) -> dict:
    conv = await db.scalar(select(Conversation).where(
        Conversation.conversation_id == conversation_id, Conversation.user_id == user.id))
    if conv is None:
        return {"items": []}
    rows = (await db.execute(select(Message).where(Message.conversation_id == conv.id)
                             .order_by(Message.id))).scalars().all()
    return {"items": [{"role": m.role, "content": m.content, "at": m.created_at.isoformat()}
                      for m in rows]}


@router.post("/conversations/{conversation_id}/agent-reply", summary="人工客服回复",
             description="客服在人工接管模式下直接回复客户（写入会话，客户端轮询可见）")
async def agent_reply(conversation_id: str, payload: dict, db: DbSession,
                      user: CurrentUser) -> dict:
    content = str(payload.get("content") or "").strip()
    if not content:
        raise PermissionDenied("回复内容不能为空")
    conv = await db.scalar(select(Conversation).where(
        Conversation.conversation_id == conversation_id))
    if conv is None:
        raise NotFoundError("会话不存在")
    # 权限：会话归属客户的客服需具备审计/客服权限（简化：audit:read 视为客服）
    perms = await permissions_of(db, user)
    if "audit:read" not in perms and conv.user_id != user.id:
        raise PermissionDenied("无权回复该会话")
    db.add(Message(conversation_id=conv.id, role="agent", content=content,
                   run_id=None, meta={"agent_id": user.id}))
    conv.last_message_at = datetime.now(UTC)
    if conv.agent_id is None:
        conv.agent_id = user.id
    await db.commit()
    return {"ok": True, "conversation_id": conversation_id, "role": "agent"}


@router.post("/conversations/{conversation_id}/takeover", summary="人工接管会话",
             description="客服接管后 AI 停止自动回复。**条件更新**实现并发安全："
                         "仅 status=active 可接管，同时接管仅一人成功（其余 409）")
async def takeover(conversation_id: str, payload: dict, db: DbSession,
                   user: CurrentUser) -> dict:
    if "audit:read" not in await permissions_of(db, user):
        raise PermissionDenied("需要客服权限")
    from sqlalchemy import update

    # 条件更新（原子）：status=active → agent_takeover；已被接管则 rowcount=0 → 409
    res = await db.execute(
        update(Conversation)
        .where(Conversation.conversation_id == conversation_id,
               Conversation.status == "active")
        .values(status="agent_takeover", agent_id=user.id))
    if res.rowcount == 0:
        existing = await db.scalar(select(Conversation).where(
            Conversation.conversation_id == conversation_id))
        if existing is None:
            raise NotFoundError("会话不存在")
        from smartsvc.api.errors import ConflictError

        raise ConflictError("该会话已被其他客服接管")
    await db.commit()
    return {"ok": True, "status": "human"}


@router.post("/conversations/{conversation_id}/resume-ai", summary="恢复 AI 模式",
             description="人工处理完成后恢复 AI 自动回复（status=active）")
async def resume_ai(conversation_id: str, payload: dict, db: DbSession,
                    user: CurrentUser) -> dict:
    if "audit:read" not in await permissions_of(db, user):
        raise PermissionDenied("需要客服权限")
    conv = await db.scalar(select(Conversation).where(
        Conversation.conversation_id == conversation_id))
    if conv is None:
        raise NotFoundError("会话不存在")
    conv.status = "active"
    await db.commit()
    return {"ok": True, "status": "active"}
