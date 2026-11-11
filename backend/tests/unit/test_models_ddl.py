"""DDL 与关键约束测试：26 表可建、P0-03 的 NULL 覆盖真实生效。"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from smartsvc.models import (
    AfterSalesRequest,
    ApprovalRecord,
    Base,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductSku,
    RefundTransaction,
    User,
)


@pytest.fixture()
def engine():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture()
def s(engine):
    with Session(engine) as sess:
        yield sess


def seed(s: Session):
    u = User(user_no="U1", phone="13800001111", nickname="t")
    s.add(u)
    s.flush()
    p = Product(product_no="P1", title="T", category="general")
    s.add(p)
    s.flush()
    sku = ProductSku(product_id=p.id, sku_no="S1", price=Decimal("100.00"), stock_qty=10)
    s.add(sku)
    s.flush()
    o = Order(order_no="ORD1", user_id=u.id, status="delivered",
              total_amount=Decimal("100.00"), paid_amount=Decimal("100.00"),
              placed_at=datetime.now(UTC), version=1)
    s.add(o)
    s.flush()
    oi = OrderItem(order_id=o.id, line_no=1, sku_id=sku.id, product_title_snapshot="T",
                   quantity=1, unit_price=Decimal("100.00"), item_paid_amount=Decimal("100.00"))
    s.add(oi)
    s.commit()
    return u, o, oi


def test_all_tables_created(engine):
    names = set(Base.metadata.tables)
    assert len(names) == 28
    insp = __import__("sqlalchemy").inspect(engine).get_table_names()
    assert set(insp) == names


def _asr(o, u, oi, **kw):
    base = dict(request_no="AS1", order_id=o.id, order_item_id=oi.id, user_id=u.id,
                type="refund_only", reason_code="no_reason", status="pending_review",
                snapshot_version=o.version)
    base.update(kw)
    return AfterSalesRequest(**base)


def test_same_item_active_blocked(s):
    """BR-AS-007：同明细第二个活动单被唯一索引拦住。"""
    u, o, oi = seed(s)
    s.add(_asr(o, u, oi, request_no="AS1"))
    s.commit()
    s.add(_asr(o, u, oi, request_no="AS2"))
    with pytest.raises(IntegrityError):
        s.commit()


def test_order_level_null_scope_blocked(s):
    """P0-03 核心：order_item_id 为 NULL 的整单售后同样被拦住。"""
    u, o, oi = seed(s)
    s.add(_asr(o, u, oi, request_no="AS1", order_item_id=None))
    s.commit()
    s.add(_asr(o, u, oi, request_no="AS2", order_item_id=None))
    with pytest.raises(IntegrityError):
        s.commit()


def test_order_and_item_scope_coexist_ok(s):
    """整单与明细 scope 不同 → 索引不拦（互斥由应用层行锁实现，BR-AS-010）。"""
    u, o, oi = seed(s)
    s.add(_asr(o, u, oi, request_no="AS1", order_item_id=None))
    s.add(_asr(o, u, oi, request_no="AS2", order_item_id=oi.id))
    s.commit()
    assert len(s.execute(select(AfterSalesRequest)).scalars().all()) == 2


def test_non_active_does_not_block(s):
    """rejected 属于非活动态，允许新建（BR-AS-012）。"""
    u, o, oi = seed(s)
    s.add(_asr(o, u, oi, request_no="AS1", status="rejected"))
    s.add(_asr(o, u, oi, request_no="AS2"))
    s.commit()
    assert len(s.execute(select(AfterSalesRequest)).scalars().all()) == 2


def test_item_scope_generated_column(s):
    u, o, oi = seed(s)
    r1 = _asr(o, u, oi, request_no="AS1")
    r2 = _asr(o, u, oi, request_no="AS2", order_item_id=None, status="rejected")
    s.add_all([r1, r2])
    s.commit()
    assert r1.item_scope == oi.id
    assert r2.item_scope == 0


def test_refund_only_one_success_per_request(s):
    """BR-TX-001：同售后单不允许两笔 success。"""
    u, o, oi = seed(s)
    r = _asr(o, u, oi)
    s.add(r)
    s.flush()
    pay = Payment(payment_no="PAY1", order_id=o.id, channel="mock",
                  amount=Decimal("100.00"), status="success")
    s.add(pay)
    s.flush()
    s.add(RefundTransaction(refund_no="RF1", request_id=r.id, payment_id=pay.id,
                            amount=Decimal("50.00"), channel="mock", status="success",
                            idem_key="k1"))
    s.commit()
    s.add(RefundTransaction(refund_no="RF2", request_id=r.id, payment_id=pay.id,
                            amount=Decimal("30.00"), channel="mock", status="success",
                            idem_key="k2"))
    with pytest.raises(IntegrityError):
        s.commit()


def test_no_self_approval_check(s):
    u, o, oi = seed(s)
    r = _asr(o, u, oi)
    s.add(r)
    s.flush()
    s.add(ApprovalRecord(approval_no="AP1", request_id=r.id, tier=1, status="approved",
                         amount=Decimal("10.00"), requester_id=u.id, decided_by=u.id,
                         decided_at=datetime.now(UTC), comment="self"))
    with pytest.raises(IntegrityError):
        s.commit()


def test_status_check_rejects_unknown(s):
    u, o, oi = seed(s)
    s.add(_asr(o, u, oi, status="draft"))     # v1.1 已删除 draft
    with pytest.raises(IntegrityError):
        s.commit()
