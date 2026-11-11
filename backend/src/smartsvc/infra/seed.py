"""演示数据（dev/test 专用）。生产不执行。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from smartsvc.constants import DEFAULT_RULE_PARAMS
from smartsvc.infra.security import hash_password
from smartsvc.models import (
    KbChunk,
    KbDocument,
    Order,
    OrderItem,
    Payment,
    Permission,
    Product,
    ProductSku,
    Role,
    RolePermission,
    RuleConfig,
    Shipment,
    User,
    UserRole,
)

ROLE_DEFS = [
    ("customer", "消费者"), ("agent", "客服坐席"), ("supervisor", "客服主管"),
    ("finance", "财务审核"), ("admin", "系统管理员"),
]
PERM_DEFS = [
    "conversation:create", "conversation:takeover", "order:read:self", "order:read:any",
    "aftersales:create:self", "aftersales:create:proxy", "aftersales:override_decision",
    "approval:decide:tier1", "approval:decide:tier2", "aftersales:retry_execute",
    "kb:manage", "prompt:manage", "audit:read", "rule:manage",
]
ROLE_PERM_MAP = {
    "customer": ["conversation:create", "order:read:self", "aftersales:create:self"],
    "agent": ["conversation:create", "conversation:takeover", "order:read:self",
              "order:read:any", "aftersales:create:self", "aftersales:create:proxy"],
    "supervisor": ["conversation:create", "conversation:takeover", "order:read:self",
                   "order:read:any", "aftersales:override_decision", "approval:decide:tier1",
                   "audit:read"],
    "finance": ["order:read:self", "order:read:any", "approval:decide:tier2", "audit:read"],
    "admin": ["order:read:self", "order:read:any", "aftersales:retry_execute", "kb:manage",
              "prompt:manage", "audit:read", "rule:manage"],
}
DEMO_PASSWORD = "Passw0rd!"


async def seed(s: AsyncSession) -> dict:
    # 生产环境红线：演示数据含固定弱密码账号，绝不允许灌入生产库。
    # 即使误配 SVC_SEED_DEMO=1，这里也必须硬失败，避免留下可登录的后门账号。
    from smartsvc.config import get_settings

    if get_settings().env == "prod":
        raise RuntimeError("演示数据（含固定弱密码账号）禁止在生产环境灌入")

    roles = {}
    for code, name in ROLE_DEFS:
        r = await s.scalar(select(Role).where(Role.code == code))
        if r is None:
            r = Role(code=code, name=name)
            s.add(r)
            await s.flush()
        roles[code] = r

    perms = {}
    for code in PERM_DEFS:
        res, act = code.split(":", 1)
        p = await s.scalar(select(Permission).where(Permission.code == code))
        if p is None:
            p = Permission(code=code, resource=res, action=act)
            s.add(p)
            await s.flush()
        perms[code] = p

    for role_code, codes in ROLE_PERM_MAP.items():
        for c in codes:
            exists = await s.scalar(select(RolePermission).where(
                RolePermission.role_id == roles[role_code].id,
                RolePermission.permission_id == perms[c].id))
            if exists is None:
                s.add(RolePermission(role_id=roles[role_code].id, permission_id=perms[c].id))

    for code, value in DEFAULT_RULE_PARAMS.items():
        if await s.scalar(select(RuleConfig).where(RuleConfig.rule_code == code)) is None:
            s.add(RuleConfig(rule_code=code, params={"value": str(value)}, status="active"))

    users: dict[str, User] = {}
    demo = [("customer", "13800000001", "顾客甲"), ("supervisor", "13800000002", "主管乙"),
            ("finance", "13800000003", "财务丙"), ("admin", "13800000004", "管理员丁")]
    for role_code, phone, nick in demo:
        u = await s.scalar(select(User).where(User.phone == phone))
        if u is None:
            u = User(user_no=f"U{phone[-4:]}", phone=phone, nickname=nick,
                     password_hash=hash_password(DEMO_PASSWORD), status="active")
            s.add(u)
            await s.flush()
        if await s.scalar(select(UserRole).where(UserRole.user_id == u.id,
                                                UserRole.role_id == roles[role_code].id)) is None:
            s.add(UserRole(user_id=u.id, role_id=roles[role_code].id))
        users[role_code] = u

    prod = await s.scalar(select(Product).where(Product.product_no == "P-HEADPHONE"))
    if prod is None:
        prod = Product(product_no="P-HEADPHONE", title="无线降噪耳机", category="general")
        s.add(prod)
        await s.flush()
    sku = await s.scalar(select(ProductSku).where(ProductSku.sku_no == "SKU-HEADPHONE"))
    if sku is None:
        sku = ProductSku(product_id=prod.id, sku_no="SKU-HEADPHONE", spec={"color": "black"},
                         price=Decimal("860.00"), stock_qty=100)
        s.add(sku)
        await s.flush()

    order = await s.scalar(select(Order).where(Order.order_no == "ORD20261101000001"))
    if order is None:
        now = datetime.now(UTC)
        order = Order(order_no="ORD20261101000001", user_id=users["customer"].id,
                      status="delivered", total_amount=Decimal("880.00"),
                      shipping_fee=Decimal("20.00"), paid_amount=Decimal("880.00"),
                      receiver_city="杭州", placed_at=now - timedelta(days=4),
                      paid_at=now - timedelta(days=4), shipped_at=now - timedelta(days=3),
                      delivered_at=now - timedelta(days=2), version=1)
        s.add(order)
        await s.flush()
        s.add(OrderItem(order_id=order.id, line_no=1, sku_id=sku.id,
                        product_title_snapshot=prod.title, quantity=1,
                        unit_price=Decimal("860.00"), item_paid_amount=Decimal("860.00"),
                        shipping_share=Decimal("20.00")))
        s.add(OrderItem(order_id=order.id, line_no=2, sku_id=sku.id,
                        product_title_snapshot="耳机收纳盒", quantity=1,
                        unit_price=Decimal("20.00"), item_paid_amount=Decimal("20.00")))
        s.add(Payment(payment_no="PAY20261101000001", order_id=order.id, channel="mock",
                      amount=Decimal("880.00"), status="success",
                      gateway_trade_no=f"GW{uuid.uuid4().hex[:12]}",
                      paid_at=now - timedelta(days=4)))
        s.add(Shipment(shipment_no="SH20261101000001", order_id=order.id, carrier="SF",
                       tracking_no="SF1234567890", status="delivered",
                       shipped_at=now - timedelta(days=3),
                       delivered_at=now - timedelta(days=2),
                       last_event_at=now - timedelta(days=2)))
    if await s.scalar(select(KbDocument).where(KbDocument.doc_no == "KB-RETURN-001")) is None:
        doc = KbDocument(doc_no="KB-RETURN-001", version=1, title="七日无理由退货政策",
                         category="policy", status="effective", visibility="public",
                         source_type="manual", content_hash="seed-1", chunk_count=2)
        s.add(doc)
        await s.flush()
        s.add(KbChunk(doc_id=doc.id, chunk_no=1, token_count=60,
                      embedding_id="kb-return-001-1",
                      content="无理由退货：自签收之日起 7 天内，商品完好、不影响二次销售可申请退货退款，"
                              "买家承担退货运费；已购运费险的由保险赔付，商家不重复退运费。"))
        s.add(KbChunk(doc_id=doc.id, chunk_no=2, token_count=60,
                      embedding_id="kb-return-001-2",
                      content="质量问题：签收 15 天内可退货或换货，运费由商家承担；1 年内可申请维修。"
                              "定制类、生鲜、已激活数字商品、已拆封个护不支持无理由退货。"))

    await s.commit()
    return {"users": {k: v.id for k, v in users.items()}, "order_no": order.order_no,
            "password": DEMO_PASSWORD}
