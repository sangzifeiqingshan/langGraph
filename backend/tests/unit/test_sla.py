"""SLA sweep + 后台任务测试（加固轮）。"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from smartsvc.infra.tasks import sla_sweep


@pytest.mark.asyncio
async def test_sla_sweep_logs_overdue_tickets(db_setup):
    """构造已超时未关闭工单 → sweep 写 sla.overdue 审计（幂等：重复执行追加审计）。"""
    from sqlalchemy import select

    from smartsvc.infra.db.session import session_scope
    from smartsvc.models import AuditLog, SupportTicket

    async with session_scope() as s:
        t = SupportTicket(
            ticket_no="TK-SLA-TEST-1", customer_id=1, title="超时工单",
            description="x", priority="urgent", status="in_progress",
            sla_due_at=datetime.now(UTC) - timedelta(hours=3))
        s.add(t)
        await s.flush()

    n = await sla_sweep()
    assert n >= 1
    async with session_scope() as s2:
        logs = (await s2.execute(select(AuditLog)
                .where(AuditLog.action == "sla.overdue"))).scalars().all()
        assert any(l.resource_id == "TK-SLA-TEST-1" for l in logs), "超时应被记录"

    # 关闭后不再扫描
    async with session_scope() as s3:
        t3 = await s3.scalar(select(SupportTicket)
                             .where(SupportTicket.ticket_no == "TK-SLA-TEST-1"))
        t3.status = "closed"
    before = await sla_sweep()
    assert before == 0


@pytest.fixture()
def db_setup():
    yield
