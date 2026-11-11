"""SQLAlchemy 2.0 模型 —— 与 04-数据库设计.md（v1.1）逐表对应，共 26 张。

跨库兼容要点：
- 主键用 BigInteger + SQLite 变体为 INTEGER（SQLite 自增要求）；
- JSONB 在 PostgreSQL 生效，其他方言退化为 JSON（测试用 SQLite）；
- item_scope 为 STORED 生成列，SQLite 3.31+ 与 PG 12+ 均支持；
- 部分唯一索引同时声明 sqlite_where / postgresql_where，保证测试与生产同语义。
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON

BigPK = BigInteger().with_variant(Integer, "sqlite")
# 小整数主键：PG 用 SMALLINT，SQLite 必须是 INTEGER 才能自增（rowid 别名要求）
SmallPK = Integer().with_variant(SmallInteger, "postgresql")
JSONType = JSON().with_variant(JSONB, "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


def _ts(nullable: bool = False):
    """时间列。

    - 非空列：Python 侧 default + **DB 侧 server_default=now()**（04 §4 要求 DEFAULT now()，
      否则任何非 ORM 写入 / 批量导入都会因 NOT NULL 失败）；
    - 可空列：不得设任何默认（否则 NULL 语义被破坏，例如 users.deleted_at 会被写成 now()，
      导致软删过滤把所有用户排除）。
    """
    if nullable:
        return mapped_column(DateTime(timezone=True), nullable=True)
    return mapped_column(DateTime(timezone=True), nullable=False,
                         default=utcnow, server_default=func.now())


# ==================== ① 主数据与权限 ====================
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    user_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(120))
    nickname: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    risk_level: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    deleted_at: Mapped[datetime | None] = _ts(nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('active','locked','deleted')", name="ck_users_status"),
        CheckConstraint("risk_level BETWEEN 0 AND 3", name="ck_users_risk"),
        Index("uq_users_phone_active", "phone", unique=True,
              sqlite_where=text("deleted_at IS NULL"),
              postgresql_where=text("deleted_at IS NULL")),
    )


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(SmallPK, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class Permission(Base):
    __tablename__ = "permissions"
    id: Mapped[int] = mapped_column(SmallPK, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    resource: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    __table_args__ = (UniqueConstraint("resource", "action", name="uq_perm_resource_action"),)


class UserRole(Base):
    __tablename__ = "user_roles"
    user_id: Mapped[int] = mapped_column(BigPK, ForeignKey("users.id"), primary_key=True)
    role_id: Mapped[int] = mapped_column(SmallPK, ForeignKey("roles.id"), primary_key=True)
    granted_by: Mapped[int | None] = mapped_column(BigPK, ForeignKey("users.id"))
    granted_at: Mapped[datetime] = _ts()


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[int] = mapped_column(SmallPK, ForeignKey("roles.id"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(SmallPK, ForeignKey("permissions.id"),
                                               primary_key=True)


# ==================== ② 交易 ====================
class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    product_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="on_sale")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class ProductSku(Base):
    __tablename__ = "product_skus"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigPK, ForeignKey("products.id"), nullable=False)
    sku_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    spec: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    stock_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="on_sale")
    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_sku_price"),
        CheckConstraint("stock_qty >= 0", name="ck_sku_stock"),
    )


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigPK, ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    shipping_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    paid_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="CNY")
    receiver_city: Mapped[str | None] = mapped_column(String(64))
    receiver_phone_masked: Mapped[str | None] = mapped_column(String(20))
    placed_at: Mapped[datetime] = _ts()
    paid_at: Mapped[datetime | None] = _ts(nullable=True)
    shipped_at: Mapped[datetime | None] = _ts(nullable=True)
    delivered_at: Mapped[datetime | None] = _ts(nullable=True)
    closed_at: Mapped[datetime | None] = _ts(nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending_pay','paid','shipped','delivered','completed','cancelled','closed')",
            name="ck_orders_status"),
        Index("idx_orders_user_time", "user_id", "placed_at"),
        Index("idx_orders_status", "status"),
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(BigPK, ForeignKey("orders.id"), nullable=False)
    line_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    sku_id: Mapped[int] = mapped_column(BigPK, ForeignKey("product_skus.id"), nullable=False)
    product_title_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    sku_spec_snapshot: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    item_paid_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_share: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    shipping_share: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    refunded_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    after_sales_status: Mapped[str] = mapped_column(String(20), nullable=False, default="none")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __table_args__ = (
        UniqueConstraint("order_id", "line_no", name="uq_item_order_line"),
        CheckConstraint("quantity > 0", name="ck_item_qty"),
        CheckConstraint("refunded_amount >= 0 AND refunded_amount <= item_paid_amount",
                        name="ck_item_refund"),
        CheckConstraint(
            "after_sales_status IN ('none','applying','processing','completed','rejected')",
            name="ck_item_as_status"),
    )


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    payment_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    order_id: Mapped[int] = mapped_column(BigPK, ForeignKey("orders.id"), nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    gateway_trade_no: Mapped[str | None] = mapped_column(String(64), unique=True)
    paid_at: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payment_amount"),
        CheckConstraint(
            "status IN ('pending','success','failed','partial_refunded','refunded')",
            name="ck_payment_status"),
        Index("idx_payments_order", "order_id"),
    )


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    shipment_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    order_id: Mapped[int] = mapped_column(BigPK, ForeignKey("orders.id"), nullable=False)
    carrier: Mapped[str] = mapped_column(String(32), nullable=False)
    tracking_no: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="created")
    shipped_at: Mapped[datetime | None] = _ts(nullable=True)
    delivered_at: Mapped[datetime | None] = _ts(nullable=True)
    last_event_at: Mapped[datetime | None] = _ts(nullable=True)
    exception_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __table_args__ = (
        UniqueConstraint("carrier", "tracking_no", name="uq_shipment_tracking"),
        CheckConstraint(
            "status IN ('created','picked','in_transit','out_for_delivery','delivered',"
            "'exception','returned')", name="ck_shipment_status"),
    )


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    shipment_id: Mapped[int] = mapped_column(BigPK, ForeignKey("shipments.id"), nullable=False)
    event_time: Mapped[datetime] = _ts()
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(128))
    raw: Mapped[dict | None] = mapped_column(JSONType)
    __table_args__ = (Index("idx_shipment_events", "shipment_id", "event_time"),)


# ==================== ③ 售后与审批 ====================
class AfterSalesRequest(Base):
    __tablename__ = "after_sales_requests"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    request_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    order_id: Mapped[int] = mapped_column(BigPK, ForeignKey("orders.id"), nullable=False)
    order_item_id: Mapped[int | None] = mapped_column(BigPK, ForeignKey("order_items.id"))
    # P0-03：生成列，让整单售后（order_item_id IS NULL）也受唯一约束覆盖
    item_scope: Mapped[int] = mapped_column(
        BigInteger, Computed("COALESCE(order_item_id, 0)", persisted=True), nullable=False)
    user_id: Mapped[int] = mapped_column(BigPK, ForeignKey("users.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_desc: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    applied_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    refunded_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    risk_score: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    approval_tier: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    snapshot_version: Mapped[int] = mapped_column(Integer, nullable=False)
    decision_snapshot: Mapped[dict | None] = mapped_column(JSONType)
    create_idem_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    execution_attempt: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    closed_at: Mapped[datetime | None] = _ts(nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending_review','approved','rejected','cancelled','waiting_intercept',"
            "'waiting_return','waiting_inspect','refunding','refunded','execution_failed',"
            "'completed','closed')", name="ck_asr_status"),
        CheckConstraint("type IN ('refund_only','return_refund','exchange','repair')",
                        name="ck_asr_type"),
        CheckConstraint("approval_tier BETWEEN 0 AND 2", name="ck_asr_tier"),
        # BR-AS-007 + BR-AS-010：同订单同范围仅一个活动单；谓词 = 非活动状态集合
        Index(
            "uq_asr_active_per_scope", "order_id", "item_scope", unique=True,
            sqlite_where=text(
                "status NOT IN ('rejected','cancelled','completed','closed','refunded')"),
            postgresql_where=text(
                "status NOT IN ('rejected','cancelled','completed','closed','refunded')"),
        ),
        Index("idx_asr_user_time", "user_id", "created_at"),
        Index("idx_asr_order", "order_id"),
    )


class AfterSalesTicket(Base):
    __tablename__ = "after_sales_tickets"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    request_id: Mapped[int] = mapped_column(BigPK, ForeignKey("after_sales_requests.id"),
                                            unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=2)
    current_handler_id: Mapped[int | None] = mapped_column(BigPK, ForeignKey("users.id"))
    sla_due_at: Mapped[datetime | None] = _ts(nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    closed_at: Mapped[datetime | None] = _ts(nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('open','in_progress','waiting_user','waiting_approval','waiting_return',"
            "'waiting_inspect','waiting_intercept','executing','completed','closed')",
            name="ck_ticket_status"),
        CheckConstraint("priority BETWEEN 1 AND 4", name="ck_ticket_priority"),
    )


class TicketEvent(Base):
    __tablename__ = "ticket_events"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(BigPK, ForeignKey("after_sales_tickets.id"),
                                           nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    operator_type: Mapped[str] = mapped_column(String(16), nullable=False)
    operator_id: Mapped[int | None] = mapped_column(BigPK)
    remark: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("operator_type IN ('system','agent','approver','job')",
                        name="ck_ticket_event_operator"),
        Index("idx_ticket_events", "ticket_id", "created_at"),
    )


class ApprovalRecord(Base):
    __tablename__ = "approval_records"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    approval_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    request_id: Mapped[int] = mapped_column(BigPK, ForeignKey("after_sales_requests.id"),
                                            nullable=False)
    attempt: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    tier: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    risk_score: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    summary: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    requester_id: Mapped[int] = mapped_column(BigPK, ForeignKey("users.id"), nullable=False)
    assigned_to: Mapped[int | None] = mapped_column(BigPK, ForeignKey("users.id"))
    decided_by: Mapped[int | None] = mapped_column(BigPK, ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = _ts(nullable=True)
    comment: Mapped[str | None] = mapped_column(Text)
    # P1-01：认领标记（不等于成功）
    consumed_at: Mapped[datetime | None] = _ts(nullable=True)
    consumed_by_run_id: Mapped[str | None] = mapped_column(String(36))
    expires_at: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        UniqueConstraint("request_id", "tier", "attempt", name="uq_approval_request_tier_attempt"),
        CheckConstraint("tier BETWEEN 1 AND 2", name="ck_approval_tier"),
        CheckConstraint("status IN ('pending','approved','rejected','expired','cancelled')",
                        name="ck_approval_status"),
        CheckConstraint("decided_by IS NULL OR decided_by <> requester_id", name="ck_no_self_approve"),
        CheckConstraint("status <> 'approved' OR decided_by IS NOT NULL", name="ck_approved_has_decider"),
        Index("idx_apr_pending", "tier", "created_at"),
    )


class RefundTransaction(Base):
    __tablename__ = "refund_transactions"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    refund_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    request_id: Mapped[int] = mapped_column(BigPK, ForeignKey("after_sales_requests.id"),
                                            nullable=False)
    payment_id: Mapped[int] = mapped_column(BigPK, ForeignKey("payments.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="processing")
    gateway_refund_no: Mapped[str | None] = mapped_column(String(64), unique=True)
    idem_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    attempt: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    executed_at: Mapped[datetime | None] = _ts(nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_refund_amount"),
        CheckConstraint("status IN ('processing','success','failed','unknown')",
                        name="ck_refund_status"),
        # BR-TX-001：同一售后单最多一笔「成功/处理中/未知」退款
        Index("uq_refund_success_per_request", "request_id", unique=True,
              sqlite_where=text("status IN ('success','processing','unknown')"),
              postgresql_where=text("status IN ('success','processing','unknown')")),
        Index("idx_refund_idem_key", "idem_key"),
    )


# ==================== ④ 对话 ====================
class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigPK, ForeignKey("users.id"), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="web")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    agent_id: Mapped[int | None] = mapped_column(BigPK, ForeignKey("users.id"))
    last_message_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime] = _ts()
    archived_at: Mapped[datetime | None] = _ts(nullable=True)
    summary: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("channel IN ('web','h5','app','agent_console')", name="ck_conv_channel"),
        CheckConstraint("status IN ('active','agent_takeover','archived')", name="ck_conv_status"),
        Index("idx_conv_user", "user_id", "last_message_at"),
    )


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(BigPK, ForeignKey("conversations.id"),
                                                 nullable=False)
    role: Mapped[str] = mapped_column(String(12), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    client_msg_id: Mapped[str | None] = mapped_column(String(64))
    run_id: Mapped[str | None] = mapped_column(String(36))
    meta: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("role IN ('user','assistant','agent','system')", name="ck_msg_role"),
        Index("idx_msg_conv", "conversation_id", "id"),
        Index("uq_msg_client", "conversation_id", "client_msg_id", unique=True,
              sqlite_where=text("client_msg_id IS NOT NULL"),
              postgresql_where=text("client_msg_id IS NOT NULL")),
    )


# ==================== ⑤ Agent 执行 ====================
class AgentRun(Base):
    __tablename__ = "agent_runs"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigPK, ForeignKey("conversations.id"),
                                                 nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(20), nullable=False)
    route: Mapped[str | None] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    step_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    steps: Mapped[list | None] = mapped_column(JSONType)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(40))
    started_at: Mapped[datetime] = _ts()
    ended_at: Mapped[datetime | None] = _ts(nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('running','succeeded','failed','interrupted','escalated')",
            name="ck_run_status"),
        CheckConstraint(
            "trigger_type IN ('user_message','approval_resume','internal_callback','retry')",
            name="ck_run_trigger"),
        Index("idx_run_conv", "conversation_id", "started_at"),
        Index("idx_run_status", "status", "started_at"),
    )


class ToolCall(Base):
    __tablename__ = "tool_calls"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    span_id: Mapped[str | None] = mapped_column(String(16))
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    args_masked: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    idempotent_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(40))
    response_digest: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("status IN ('ok','error','timeout','conflict','skipped')",
                        name="ck_toolcall_status"),
        Index("idx_toolcall_run", "run_id", "created_at"),
        Index("idx_toolcall_trace", "trace_id"),
        Index("idx_toolcall_name", "tool_name", "created_at"),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    actor_type: Mapped[str] = mapped_column(String(12), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(BigPK)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    before: Mapped[dict | None] = mapped_column(JSONType)
    after: Mapped[dict | None] = mapped_column(JSONType)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(45))
    trace_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("actor_type IN ('user','agent','system','job')", name="ck_audit_actor"),
        CheckConstraint("result IN ('success','failure','denied')", name="ck_audit_result"),
        Index("idx_audit_resource", "resource_type", "resource_id", "created_at"),
        Index("idx_audit_actor", "actor_type", "actor_id", "created_at"),
    )


# ==================== ⑥ 知识库 ====================
class KbDocument(Base):
    __tablename__ = "kb_documents"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    doc_no: Mapped[str] = mapped_column(String(40), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    visibility: Mapped[str] = mapped_column(String(16), nullable=False, default="public")
    effective_from: Mapped[datetime | None] = _ts(nullable=True)
    effective_to: Mapped[datetime | None] = _ts(nullable=True)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="upload")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[int | None] = mapped_column(BigPK)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        UniqueConstraint("doc_no", "version", name="uq_kb_doc_version"),
        CheckConstraint("status IN ('draft','effective','expired','disabled')", name="ck_kb_status"),
        CheckConstraint("visibility IN ('public','internal')", name="ck_kb_visibility"),
        Index("uq_kb_one_effective", "doc_no", unique=True,
              sqlite_where=text("status = 'effective'"),
              postgresql_where=text("status = 'effective'")),
    )


class KbChunk(Base):
    __tablename__ = "kb_chunks"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    doc_id: Mapped[int] = mapped_column(BigPK, ForeignKey("kb_documents.id"), nullable=False)
    chunk_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    meta: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (UniqueConstraint("doc_id", "chunk_no", name="uq_kb_chunk"),)


# ==================== ⑦ 幂等与配置 ====================
class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    idem_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    biz_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    response_snapshot: Mapped[dict | None] = mapped_column(JSONType)
    error_code: Mapped[str | None] = mapped_column(String(40))
    expires_at: Mapped[datetime] = _ts()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("status IN ('processing','success','failed','unknown','stale')",
                        name="ck_idem_status"),
        Index("idx_idem_status", "status", "updated_at"),
    )


class RuleConfig(Base):
    __tablename__ = "rule_configs"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    params: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    effective_from: Mapped[datetime] = _ts()
    updated_by: Mapped[int | None] = mapped_column(BigPK)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("status IN ('draft','active','retired')", name="ck_rule_status"),
        Index("uq_rule_active", "rule_code", unique=True,
              sqlite_where=text("status = 'active'"),
              postgresql_where=text("status = 'active'")),
    )


class SupportTicket(Base):
    """普通客服工单（最终交付冲刺）：独立于售后申请的状态机与实体。

    与 AfterSalesTicket（售后流转工单）分离：普通客服工单承载咨询/投诉/
    转人工等非退款流程，避免两套业务共用一个状态机。
    """
    __tablename__ = "support_tickets"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(BigPK, ForeignKey("users.id"), nullable=False)
    order_no: Mapped[str | None] = mapped_column(String(40))
    conversation_id: Mapped[str | None] = mapped_column(String(36))
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    priority: Mapped[str] = mapped_column(String(12), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="new")
    assignee_id: Mapped[int | None] = mapped_column(BigPK, ForeignKey("users.id"))
    team: Mapped[str] = mapped_column(String(24), nullable=False, default="web")
    sla_due_at: Mapped[datetime | None] = _ts(nullable=True)
    first_response_at: Mapped[datetime | None] = _ts(nullable=True)
    resolved_at: Mapped[datetime | None] = _ts(nullable=True)
    closed_at: Mapped[datetime | None] = _ts(nullable=True)
    result: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("priority IN ('low','normal','high','urgent')", name="ck_st_priority"),
        CheckConstraint("status IN ('new','assigned','in_progress','waiting_customer',"
                        "'waiting_internal','resolved','closed','reopened')",
                        name="ck_st_status"),
        Index("ix_st_assignee_status", "assignee_id", "status"),
        Index("ix_st_customer", "customer_id"),
    )


class SupportTicketEvent(Base):
    """工单事件流：状态变化 / 内部备注 / 客户可见回复（internal=False）。"""
    __tablename__ = "support_ticket_events"
    id: Mapped[int] = mapped_column(BigPK, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(BigPK,
                                           ForeignKey("support_tickets.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)   # status_change/note/reply
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    operator_id: Mapped[int | None] = mapped_column(BigPK)
    operator_type: Mapped[str] = mapped_column(String(16), nullable=False)
    internal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    content: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("type IN ('status_change','note','reply')", name="ck_ste_type"),
        CheckConstraint("operator_type IN ('system','agent','approver','job',"
                        "'customer','ai')", name="ck_ste_operator"),
        Index("ix_ste_ticket", "ticket_id"),
    )
