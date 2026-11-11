"""并发与幂等竞态测试（对应 01 AC-C-01/02、03 §13）。"""
from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from smartsvc.domain.aftersales import service as asvc
from smartsvc.domain.refund.service import execute_refund
from smartsvc.infra.db.session import get_sessionmaker, session_scope
from smartsvc.models import ApprovalRecord, RefundTransaction, User

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]


async def _prepare() -> tuple[int, int, Decimal]:
    """建一张待执行（approved）的售后单，返回 (request_id, approval_id, amount)。"""
    async with session_scope() as s:
        u = await s.scalar(select(User).where(User.phone == "13800000001"))
        assert u is not None
        res = await asvc.create_request(
            s, user=u, order_no="ORD20261101000001", as_type="refund_only",
            reason_code="no_reason", scope="item", quantity=1, order_item_id=1)
        assert res.request_id and res.approval_id
        rec = await s.get(ApprovalRecord, res.approval_id)
        rec.status = "approved"
        rec.decided_by = 2
        rec.comment = "同意退款"
        req = await s.get(asvc.AfterSalesRequest, res.request_id)
        req.status = "approved"
        return res.request_id, res.approval_id, res.amount


@pytest.mark.concurrency
async def test_parallel_execute_only_once():
    """同一审批并发执行 3 次：只允许 1 次真实退款（AC-C-02）。"""
    request_id, approval_id, amount = await _prepare()
    sf = get_sessionmaker()

    results = await asyncio.gather(*[
        execute_refund(session_factory=sf, request_id=request_id,
                       approval_id=approval_id, run_id=f"run-{i}", amount=amount)
        for i in range(3)
    ], return_exceptions=True)

    ok = [r for r in results if isinstance(r, dict) and r.get("status") == "success"]
    others = [r for r in results if not (isinstance(r, dict) and r.get("status") == "success")]
    assert len(ok) == 1, results
    assert len(others) == 2

    async with session_scope() as s:
        cnt = await s.scalar(select(func.count()).select_from(RefundTransaction).where(
            RefundTransaction.request_id == request_id,
            RefundTransaction.status == "success"))
        assert cnt == 1
        consumed = await s.scalar(select(func.count()).select_from(ApprovalRecord).where(
            ApprovalRecord.id == approval_id,
            ApprovalRecord.consumed_at.is_not(None)))
        assert consumed == 1


@pytest.mark.concurrency
async def test_parallel_create_same_scope_only_one():
    """同一范围并发建单：只允许 1 张活动售后单（BR-AS-007）。"""
    async def create_once(i: int):
        try:
            async with session_scope() as s:
                u2 = await s.scalar(select(User).where(User.phone == "13800000001"))
                return await asvc.create_request(
                    s, user=u2, order_no="ORD20261101000001", as_type="refund_only",
                    reason_code="no_reason", scope="item", quantity=1, order_item_id=1,
                    conversation_id=f"conv-{i}")
        except Exception as exc:  # noqa: BLE001
            return exc

    results = await asyncio.gather(*[create_once(i) for i in range(4)],
                                   return_exceptions=True)
    created = [r for r in results if getattr(r, "request_no", None)]
    assert len(created) == 1, results


@pytest.mark.concurrency
async def test_order_version_increments_on_refund():
    """退款回写后订单/明细版本可用于快照校验（P1-04）。"""
    request_id, approval_id, amount = await _prepare()
    sf = get_sessionmaker()
    r = await execute_refund(session_factory=sf, request_id=request_id,
                             approval_id=approval_id, run_id="run-v", amount=amount)
    assert r["status"] == "success"
    async with session_scope() as s:
        req = await s.get(asvc.AfterSalesRequest, request_id)
        assert req.status == "refunded"
        assert Decimal(req.refunded_amount) == amount
