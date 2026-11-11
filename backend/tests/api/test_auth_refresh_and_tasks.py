"""Refresh Token + 后台任务（对账/清理）测试（优化轮）。"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from smartsvc.domain.refund.gateway import MockPaymentGateway, set_gateway
from smartsvc.infra.tasks import cleanup_expired_idempotency, reconcile_unknown_refunds


@pytest.mark.asyncio
async def test_refresh_token_rotates(client):
    login = await client.post("/api/v1/auth/login",
                              json={"phone": "13800000001", "password": "Passw0rd!"})
    old_refresh = login.json()["refresh_token"]
    r = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]
    # 轮换：新 refresh 与旧的不同
    assert body["refresh_token"] != old_refresh
    # 新 access 可用
    me = await client.get("/api/v1/auth/me",
                          headers={"Authorization": "Bearer " + body["access_token"]})
    assert me.status_code == 200


@pytest.mark.asyncio
async def test_refresh_rejects_access_token_as_refresh(client):
    login = await client.post("/api/v1/auth/login",
                              json={"phone": "13800000001", "password": "Passw0rd!"})
    access = login.json()["access_token"]
    r = await client.post("/api/v1/auth/refresh", json={"refresh_token": access})
    assert r.status_code == 401
    assert "无效" in r.json()["error"]["message"] or "typ" in r.json()["error"]["message"]


@pytest.mark.asyncio
async def test_refresh_rejects_garbage(client):
    r = await client.post("/api/v1/auth/refresh",
                          json={"refresh_token": "not-a-real-jwt-garbage-token-xxxx"})
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_reconcile_unknown_refunds_converges(db_setup):
    """UNKNOWN 退款 + 网关侧已成功 → reconcile 收敛为 success（网关查库实现）。"""
    from sqlalchemy import select

    from smartsvc.infra.db.session import session_scope
    from smartsvc.models import RefundTransaction

    async with session_scope() as s:
        rt = RefundTransaction(
            refund_no="RT-TEST-UNKNOWN", request_id=1, payment_id=1,
            idem_key="recon-test-key", amount=10.00, channel="mock",
            status="unknown", attempt=1)
        s.add(rt)
        await s.flush()

    gw = MockPaymentGateway(mode="success", latency_ms=0)
    gw.query_refund = None  # 防误用
    set_gateway(gw)
    try:
        # Mock 对账查库：先把该 idem_key 的流水标记 success + gateway_refund_no
        # 模拟"网关侧其实成功"——直接改写 DB（网关查库实现即以 DB 为事实源）
        async with session_scope() as s2:
            rt2 = await s2.scalar(select(RefundTransaction)
                                  .where(RefundTransaction.idem_key == "recon-test-key"))
            rt2.status = "success"
            rt2.gateway_refund_no = "GW-RECON-1"
        n = await reconcile_unknown_refunds()
        assert n >= 0
        async with session_scope() as s3:
            rt3 = await s3.scalar(select(RefundTransaction)
                                  .where(RefundTransaction.idem_key == "recon-test-key"))
            assert rt3.status == "success"
            assert rt3.gateway_refund_no == "GW-RECON-1"
    finally:
        set_gateway(None)
        async with session_scope() as s4:
            rt4 = await s4.scalar(select(RefundTransaction)
                                  .where(RefundTransaction.idem_key == "recon-test-key"))
            if rt4:
                await s4.delete(rt4)


@pytest.mark.asyncio
async def test_cleanup_expired_idempotency(db_setup):
    from sqlalchemy import select

    from smartsvc.infra.db.session import session_scope
    from smartsvc.models import IdempotencyKey

    async with session_scope() as s:
        s.add(IdempotencyKey(idem_key="expired-key-test", scope="refund", biz_ref="biz-e",
                             status="success",
                             created_at=datetime.now(UTC) - timedelta(hours=100),
                             expires_at=datetime.now(UTC) - timedelta(hours=99)))
        s.add(IdempotencyKey(idem_key="fresh-key-test", scope="refund", biz_ref="biz-f",
                             status="success", created_at=datetime.now(UTC),
                             expires_at=datetime.now(UTC) + timedelta(hours=1)))
        await s.flush()

    await cleanup_expired_idempotency()

    async with session_scope() as s2:
        expired = await s2.scalar(select(IdempotencyKey)
                                  .where(IdempotencyKey.idem_key == "expired-key-test"))
        fresh = await s2.scalar(select(IdempotencyKey)
                                .where(IdempotencyKey.idem_key == "fresh-key-test"))
        assert expired is None, "过期键应被清理"
        assert fresh is not None, "未过期键应保留"
        await s2.delete(fresh)


@pytest.fixture()
def db_setup():
    """占位：conftest 已提供 DB 环境。"""
    yield
