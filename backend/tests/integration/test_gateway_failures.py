"""网关故障路径集成测试（P2-9）：not_sent / timeout / rejected / 重复消费。"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from smartsvc.constants import REFUND_UNKNOWN
from smartsvc.domain.aftersales import service as asvc
from smartsvc.domain.approval.service import ApprovalAlreadyConsumed, consume_approval
from smartsvc.domain.idempotency.service import IDEM_UNKNOWN
from smartsvc.domain.refund.gateway import (
    MockPaymentGateway,
    set_gateway,
)
from smartsvc.infra.db.session import get_sessionmaker, session_scope
from smartsvc.models import (
    AfterSalesRequest,
    ApprovalRecord,
    IdempotencyKey,
    RefundTransaction,
    User,
)


async def _prepare_approved():
    """建一张已批准的售后单（860 元 → tier1），返回 (request_id, approval_id, amount)。"""
    async with session_scope() as s:
        u = await s.scalar(select(User).where(User.phone == "13800000001"))
        res = await asvc.create_request(
            s, user=u, order_no="ORD20261101000001", as_type="refund_only",
            reason_code="no_reason", scope="item", quantity=1, order_item_id=1)
        assert res.request_id and res.approval_id
        rec = await s.get(ApprovalRecord, res.approval_id)
        rec.status = "approved"
        rec.decided_by = 2
        rec.comment = "故障路径测试"
        req = await s.get(asvc.AfterSalesRequest, res.request_id)
        req.status = "approved"
        return res.request_id, res.approval_id, res.amount


@pytest.fixture()
def gateway_mode(request):
    """注入指定故障模式，测完恢复默认。"""
    g = MockPaymentGateway(mode=request.param, latency_ms=0)
    set_gateway(g)
    yield g
    set_gateway(None)   # 恢复默认


@pytest.mark.integration
@pytest.mark.parametrize("gateway_mode", ["not_sent"], indirect=True)
async def test_gateway_not_sent_is_retryable_and_no_transaction(gateway_mode):
    """网关连接未建立 → retryable，退款流水被删除，允许安全重试。"""
    request_id, approval_id, amount = await _prepare_approved()
    from smartsvc.domain.refund.service import execute_refund

    result = await execute_refund(session_factory=get_sessionmaker(),
                                  request_id=request_id, approval_id=approval_id,
                                  run_id="t-not-sent", amount=amount)
    assert result["status"] == "retryable", result
    assert result["error_code"] == "NOT_SENT"
    async with session_scope() as s:
        rts = (await s.execute(
            select(RefundTransaction).where(RefundTransaction.request_id == request_id)
        )).scalars().all()
        assert rts == [], "not_sent 不得留下半截流水"


@pytest.mark.integration
@pytest.mark.parametrize("gateway_mode", ["timeout"], indirect=True)
async def test_gateway_timeout_marks_unknown(gateway_mode):
    """响应丢失 → unknown：禁止重试，只能对账。"""
    request_id, approval_id, amount = await _prepare_approved()
    from smartsvc.domain.refund.service import execute_refund

    result = await execute_refund(session_factory=get_sessionmaker(),
                                  request_id=request_id, approval_id=approval_id,
                                  run_id="t-timeout", amount=amount)
    assert result["status"] == "unknown", result
    async with session_scope() as s:
        rt = await s.scalar(select(RefundTransaction).where(
            RefundTransaction.request_id == request_id))
        assert rt.status == REFUND_UNKNOWN
        ik = await s.scalar(select(IdempotencyKey).where(IdempotencyKey.idem_key == rt.idem_key))
        assert ik.status == IDEM_UNKNOWN


@pytest.mark.integration
@pytest.mark.parametrize("gateway_mode", ["rejected"], indirect=True)
async def test_gateway_rejected_marks_execution_failed(gateway_mode):
    """网关明确拒绝 → failed，售后单进入 execution_failed（可补偿）。"""
    request_id, approval_id, amount = await _prepare_approved()
    from smartsvc.constants import AS_EXECUTION_FAILED
    from smartsvc.domain.refund.service import execute_refund

    result = await execute_refund(session_factory=get_sessionmaker(),
                                  request_id=request_id, approval_id=approval_id,
                                  run_id="t-rejected", amount=amount)
    assert result["status"] == "failed", result
    async with session_scope() as s:
        req = await s.get(AfterSalesRequest, request_id)
        assert req.status == AS_EXECUTION_FAILED


@pytest.mark.integration
async def test_approval_consume_twice_raises():
    """审批结论只能被认领一次：第二次 consume 抛 ApprovalAlreadyConsumed。"""
    request_id, approval_id, _amount = await _prepare_approved()
    async with session_scope() as s:
        await consume_approval(s, approval_id=approval_id, run_id="run-1")
        with pytest.raises(ApprovalAlreadyConsumed):
            await consume_approval(s, approval_id=approval_id, run_id="run-2")
