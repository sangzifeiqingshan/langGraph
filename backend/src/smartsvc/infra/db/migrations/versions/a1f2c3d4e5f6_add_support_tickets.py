"""add support tickets: customer-service ticket entity separate from aftersales.

Revision ID: a1f2c3d4e5f6
Revises: 83b6a0add007
Create Date: 2026-11-11
"""
import sqlalchemy as sa
from alembic import op

revision = "a1f2c3d4e5f6"
down_revision = "83b6a0add007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_tickets",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("ticket_no", sa.String(32), unique=True, nullable=False),
        sa.Column("customer_id", sa.BigInteger, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("order_no", sa.String(40)),
        sa.Column("conversation_id", sa.String(36)),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("priority", sa.String(12), nullable=False, server_default="normal"),
        sa.Column("status", sa.String(20), nullable=False, server_default="new"),
        sa.Column("assignee_id", sa.BigInteger, sa.ForeignKey("users.id")),
        sa.Column("team", sa.String(24), nullable=False, server_default="web"),
        sa.Column("sla_due_at", sa.DateTime(timezone=True)),
        sa.Column("first_response_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("result", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("priority IN ('low','normal','high','urgent')", name="ck_st_priority"),
        sa.CheckConstraint("status IN ('new','assigned','in_progress','waiting_customer',"
                           "'waiting_internal','resolved','closed','reopened')", name="ck_st_status"),
    )
    op.create_index("ix_st_assignee_status", "support_tickets", ["assignee_id", "status"])
    op.create_index("ix_st_customer", "support_tickets", ["customer_id"])
    op.create_table(
        "support_ticket_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("ticket_id", sa.BigInteger, sa.ForeignKey("support_tickets.id"), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("from_status", sa.String(20)),
        sa.Column("to_status", sa.String(20)),
        sa.Column("operator_id", sa.BigInteger),
        sa.Column("operator_type", sa.String(16), nullable=False),
        sa.Column("internal", sa.Boolean, nullable=False, server_default=sa.text("0")),
        sa.Column("content", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("type IN ('status_change','note','reply')", name="ck_ste_type"),
        sa.CheckConstraint("operator_type IN ('system','agent','approver','job',"
                           "'customer','ai')", name="ck_ste_operator"),
    )
    op.create_index("ix_ste_ticket", "support_ticket_events", ["ticket_id"])


def downgrade() -> None:
    op.drop_table("support_ticket_events")
    op.drop_index("ix_st_customer", table_name="support_tickets")
    op.drop_index("ix_st_assignee_status", table_name="support_tickets")
    op.drop_table("support_tickets")
