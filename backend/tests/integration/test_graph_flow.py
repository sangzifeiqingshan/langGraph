"""图编排测试：真实 interrupt + resume + Checkpointer 持久化。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from langgraph.types import Command
from sqlalchemy import func, select

from smartsvc.graph.builder import get_graph, graph_config, reset_graph
from smartsvc.graph.checkpoint import checkpointer_mode, reset_checkpointer
from smartsvc.graph.state import new_state
from smartsvc.infra.db.session import session_scope
from smartsvc.models import AfterSalesRequest, ApprovalRecord, RefundTransaction, User
from tests.conftest import auth

ORDER_NO = "ORD20261101000001"


@pytest.mark.integration
async def test_graph_interrupt_then_resume(client, customer_token, supervisor_token):
    """860 元 → 图在 approval_gate 中断 → 审批 → Command(resume) → 执行成功。"""
    r = await client.post("/api/v1/agent/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "refund_only", "reason_code": "no_reason",
        "scope": "item", "quantity": 1, "order_item_id": 1,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "interrupted", body
    assert body["interrupt"], "应返回中断载荷"
    assert body["approval_id"]
    assert body["request_status"] == "pending_review"
    thread_id = body["thread_id"]

    # 审批 → 应走 resume 而非直连
    r = await client.post(f"/api/v1/approvals/{body['approval_id']}/decide",
                          headers=auth(supervisor_token),
                          json={"approve": True, "comment": "图 resume 测试，同意退款"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["resumed"] is True, out
    assert out["execution"]["status"] == "success", out
    assert out["thread_id"] == thread_id

    r = await client.get(f"/api/v1/aftersales/{body['request_no']}",
                         headers=auth(customer_token))
    assert r.json()["status"] == "refunded"


@pytest.mark.integration
async def test_graph_auto_pass_no_interrupt(client, customer_token):
    """20 元 → 自动通过，图不中断，直接执行。"""
    r = await client.post("/api/v1/agent/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "refund_only", "reason_code": "no_reason",
        "scope": "item", "quantity": 1, "order_item_id": 2,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed", body
    assert body["approval_id"] is None
    assert body["final_answer"] and "退款" in body["final_answer"]


@pytest.mark.integration
async def test_graph_reject_quantity(client, customer_token):
    """数量超限 → 规则拒绝 → 图正常结束并给出原因。"""
    r = await client.post("/api/v1/agent/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "refund_only", "reason_code": "no_reason",
        "scope": "item", "quantity": 9, "order_item_id": 1,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "completed", body
    assert body["request_no"] is None
    assert "不符合售后条件" in (body["final_answer"] or "")


@pytest.mark.integration
async def test_graph_missing_order_falls_back(client, customer_token):
    r = await client.post("/api/v1/agent/aftersales", headers=auth(customer_token), json={
        "message": "我想退货", "order_no": "", "type": "refund_only",
    })
    assert r.status_code == 200
    assert r.json()["status"] == "completed"
    assert "转接人工" in (r.json()["final_answer"] or "")


@pytest.mark.integration
async def test_checkpointer_persists_across_graph_rebuild():
    """跨"进程重启"（重建 graph + checkpointer）后仍能 resume —— 证明状态真的落盘。"""
    db_dir = Path(tempfile.mkdtemp(prefix="svc-ckpt-"))
    ckpt = db_dir / "ckpt.sqlite"
    os.environ["SVC_CHECKPOINT_DSN"] = f"sqlite:///{ckpt.as_posix()}"

    from smartsvc.config import get_settings

    get_settings.cache_clear()
    await reset_graph()
    await reset_checkpointer()

    async with session_scope() as s:
        user = await s.scalar(select(User).where(User.phone == "13800000001"))

    thread_id = "as-persist-001"
    try:
        graph = await get_graph()
        assert checkpointer_mode() == "sqlite", checkpointer_mode()
        state = new_state(thread_id=thread_id, run_id="run-p1", user_id=user.id,
                          user_input="订单要退款", order_no=ORDER_NO,
                          as_type="refund_only", reason_code="no_reason",
                          scope="item", quantity=1, order_item_id=1,
                          conversation_id=thread_id)
        out = await graph.ainvoke(state, config=graph_config(thread_id))
        assert out.get("__interrupt__"), "应中断"
        payload = out["__interrupt__"][0].value
        approval_id = payload["approval_id"]
        request_no = payload["request_no"]
        assert approval_id and request_no

        # —— 模拟进程重启：丢弃内存中的 graph 与 checkpointer 连接 ——
        await reset_graph()
        await reset_checkpointer()

        # 审批落库（模拟审批人操作：审批单 approved + 售后单 approved）
        async with session_scope() as s:
            rec = await s.get(ApprovalRecord, approval_id)
            rec.status = "approved"
            rec.decided_by = 2
            rec.decided_at = rec.created_at
            rec.comment = "重启后恢复测试"
            req = await s.scalar(select(AfterSalesRequest).where(
                AfterSalesRequest.request_no == request_no))
            req.status = "approved"
            req.approved_amount = rec.amount

        graph2 = await get_graph()
        out2 = await graph2.ainvoke(
            Command(resume={"approval_id": approval_id, "status": "approved"}),
            config=graph_config(thread_id))

        ops = [o for o in (out2.get("executed_ops") or []) if o.get("op") == "refund"]
        assert ops and ops[0]["status"] == "success", out2
        async with session_scope() as s:
            req = await s.scalar(select(AfterSalesRequest).where(
                AfterSalesRequest.request_no == request_no))
            assert req.status == "refunded"
            cnt = await s.scalar(select(func.count()).select_from(RefundTransaction).where(
                RefundTransaction.request_id == req.id,
                RefundTransaction.status == "success"))
            assert cnt == 1
    finally:
        await reset_graph()
        await reset_checkpointer()
        os.environ.pop("SVC_CHECKPOINT_DSN", None)
        get_settings.cache_clear()
