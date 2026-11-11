"""审批服务：决策（乐观锁）+ 认领（consumed_at）+ 消费语义分离（03 §12.6）。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from smartsvc.models import ApprovalRecord


class ApprovalAlreadyConsumed(Exception):
    """审批结论已被某次执行认领（affected_rows=0）。"""


class ApprovalConflict(Exception):
    """并发决策：WHERE status='pending' 未命中。"""


class ApprovalNotFound(Exception):
    pass


class SelfApprovalForbidden(Exception):
    pass


def build_approval_no() -> str:
    return f"AP{datetime.now(UTC):%Y%m%d%H%M%S}{uuid.uuid4().hex[:4].upper()}"


async def create_approval(
    s: AsyncSession, *, request_id: int, tier: int, amount: Decimal,
    requester_id: int, summary: dict, risk_score: Decimal | None = None,
    attempt: int = 1, ttl_hours: int = 24,
) -> ApprovalRecord:
    now = datetime.now(UTC)
    rec = ApprovalRecord(
        approval_no=build_approval_no(), request_id=request_id, tier=tier, status="pending",
        amount=amount, risk_score=risk_score, summary=summary, requester_id=requester_id,
        attempt=attempt, created_at=now, expires_at=now + timedelta(hours=ttl_hours),
    )
    s.add(rec)
    await s.flush()
    return rec


async def decide(
    s: AsyncSession, *, approval_id: int, decided_by: int, approve: bool,
    comment: str, allowed_tiers: tuple[int, ...],
) -> ApprovalRecord:
    """审批决策。禁止自审、禁越权、禁重复决策。"""
    rec = await s.get(ApprovalRecord, approval_id)
    if rec is None:
        raise ApprovalNotFound(str(approval_id))
    if rec.requester_id == decided_by:
        raise SelfApprovalForbidden()
    if rec.tier not in allowed_tiers:
        raise ApprovalConflict(f"tier={rec.tier} not allowed")
    if not comment or len(comment.strip()) < 5:
        raise ApprovalConflict("COMMENT_REQUIRED")

    target = "approved" if approve else "rejected"
    now = datetime.now(UTC)
    # 悲观锁 + 状态校验：PG 上 with_for_update 提供真实并发保护；
    # SQLite 无行锁，退化为状态检查（测试环境足够）。
    locked = await s.get(ApprovalRecord, approval_id, with_for_update=True)
    if locked is None:
        raise ApprovalNotFound(str(approval_id))
    if locked.status != "pending":
        raise ApprovalConflict("ALREADY_DECIDED")
    locked.status = target
    locked.decided_by = decided_by
    locked.decided_at = now
    locked.comment = comment.strip()
    await s.flush()
    return locked


async def consume_approval(s: AsyncSession, *, approval_id: int, run_id: str) -> None:
    """认领审批结论：只有第一次成功（03 §12.6）。"""
    now = datetime.now(UTC)
    rec = await s.get(ApprovalRecord, approval_id, with_for_update=True)
    if rec is None or rec.status != "approved" or rec.consumed_at is not None:
        raise ApprovalAlreadyConsumed(str(approval_id))
    rec.consumed_at = now
    rec.consumed_by_run_id = run_id
    await s.flush()


async def get_pending(s: AsyncSession, *, tier: int | None = None) -> list[ApprovalRecord]:
    stmt = select(ApprovalRecord).where(ApprovalRecord.status == "pending")
    if tier is not None:
        stmt = stmt.where(ApprovalRecord.tier == tier)
    return list((await s.execute(stmt.order_by(ApprovalRecord.created_at))).scalars().all())


async def expire_overdue(s: AsyncSession, *, now: datetime | None = None) -> int:
    """超时未决：置 expired（BR-AP-005 的兜底；升级提醒由任务实现）。"""
    now = now or datetime.now(UTC)
    res = await s.execute(
        update(ApprovalRecord)
        .where(ApprovalRecord.status == "pending", ApprovalRecord.expires_at < now)
        .values(status="expired")
    )
    return res.rowcount or 0
