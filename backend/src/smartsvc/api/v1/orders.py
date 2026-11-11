"""订单查询接口（只读）。"""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter
from sqlalchemy import select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of
from smartsvc.api.errors import NotFoundError, PermissionDenied
from smartsvc.constants import PERM_ORDER_READ_ANY
from smartsvc.models import Order, OrderItem

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("/{order_no}", summary="订单详情",
             description="按订单号查订单与明细；非本人订单需 order:read:any 权限")
async def get_order(order_no: str, db: DbSession, user: CurrentUser) -> dict:
    order = await db.scalar(select(Order).where(Order.order_no == order_no))
    if order is None:
        raise NotFoundError("订单不存在")
    perms = await permissions_of(db, user)
    if order.user_id != user.id and PERM_ORDER_READ_ANY not in perms:
        raise PermissionDenied("无权访问该订单")
    items = (await db.execute(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.line_no)
    )).scalars().all()
    return {
        "order_no": order.order_no,
        "status": order.status,
        "version": order.version,
        "paid_amount": str(order.paid_amount.quantize(Decimal("0.01"))),
        "shipping_fee": str(order.shipping_fee),
        "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
        "items": [
            {"order_item_id": i.id, "title": i.product_title_snapshot,
             "quantity": i.quantity, "item_paid_amount": str(i.item_paid_amount),
             "shipping_share": str(i.shipping_share),
             "refunded_amount": str(i.refunded_amount),
             "after_sales_status": i.after_sales_status, "version": i.version}
            for i in items
        ],
    }
