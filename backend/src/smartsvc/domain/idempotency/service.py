"""幂等键服务：原子认领 + 状态推进 + 分级保留（04 §4.7）。

正确性来自 `idempotency_keys.idem_key` 的唯一索引，不依赖 Redis。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from smartsvc.constants import (
    IDEM_FAILED,
    IDEM_PROCESSING,
    IDEM_STALE,
    IDEM_SUCCESS,
    IDEM_UNKNOWN,
)
from smartsvc.models import IdempotencyKey

# P1-06：退款类保留 3 年（与审计同期），其他 7 天
RETAIN_DAYS_REFUND = 3 * 365
RETAIN_DAYS_DEFAULT = 7


class OperationInProgress(Exception):
    pass


@dataclass
class AcquireResult:
    acquired: bool
    status: str
    snapshot: dict | None = None
    error_code: str | None = None


def build_refund_key(request_no: str, approval_id: int | str, amount: Decimal) -> str:
    """BR-TX-002：键含业务单号 + 操作 + 审批单 + 金额。

    amount 变化必须视为不同操作（部分退款语义），approval_id 区分"驳回后重新审批"。
    """
    raw = f"{request_no}:refund:{approval_id}:{amount.quantize(Decimal('0.01'))}"
    return hashlib.sha256(raw.encode()).hexdigest()


def build_create_key(conversation_id: str, order_no: str, as_type: str,
                     scope_key: int, client_msg_id: str = "none") -> str:
    """BR-TX-007（D-21 修订）：键不含时间戳，但**必须含 client_msg_id**——

    - 同一 client_msg_id 重发 → 同键 → 幂等命中（防网络重发/双击）；
    - 单据完结后的合法再申请 → 新 client_msg_id → 新键，不被旧键阻断。
    """
    raw = f"{conversation_id}:{order_no}:{atype_kw(as_type)}:{scope_key}:{client_msg_id}"
    return hashlib.sha256(raw.encode()).hexdigest()


def atype_kw(as_type: str) -> str:
    return as_type


async def acquire(
    s: AsyncSession, *, key: str, scope: str, biz_ref: str,
) -> AcquireResult:
    """原子认领。返回 acquired=True 表示本次获得执行权。"""
    retain = RETAIN_DAYS_REFUND if scope == "aftersales.refund" else RETAIN_DAYS_DEFAULT
    now = datetime.now(UTC)
    row = IdempotencyKey(
        idem_key=key, scope=scope, biz_ref=biz_ref, status=IDEM_PROCESSING,
        expires_at=now + timedelta(days=retain), created_at=now, updated_at=now,
    )
    s.add(row)
    try:
        await s.flush()
        return AcquireResult(True, IDEM_PROCESSING)
    except IntegrityError:
        await s.rollback()
        existing = await s.scalar(select(IdempotencyKey).where(IdempotencyKey.idem_key == key))
        if existing is None:                      # 并发下被别的会话删了，重试一次
            raise OperationInProgress(key) from None
        return AcquireResult(False, existing.status, existing.response_snapshot,
                             existing.error_code)


async def complete(
    s: AsyncSession, *, key: str, status: str,
    snapshot: dict | None = None, error_code: str | None = None,
) -> None:
    row = await s.scalar(select(IdempotencyKey).where(IdempotencyKey.idem_key == key))
    if row is None:
        return
    row.status = status
    row.response_snapshot = snapshot if snapshot is not None else row.response_snapshot
    row.error_code = error_code
    row.updated_at = datetime.now(UTC)
    await s.flush()


async def mark_stale(s: AsyncSession, *, key: str) -> None:
    await complete(s, key=key, status=IDEM_STALE, error_code="HUNG")


async def reconcile_unknown(s: AsyncSession, *, key: str, succeeded: bool) -> None:
    """对账结果回写：只允许 unknown → success/failed。"""
    row = await s.scalar(select(IdempotencyKey).where(IdempotencyKey.idem_key == key))
    if row is None or row.status != IDEM_UNKNOWN:
        return
    row.status = IDEM_SUCCESS if succeeded else IDEM_FAILED
    row.updated_at = datetime.now(UTC)
    await s.flush()


async def reset_for_retry(s: AsyncSession, *, key: str) -> bool:
    """仅 failed 允许重置（03 §12.6.3）；unknown 一律拒绝。"""
    row = await s.scalar(select(IdempotencyKey).where(IdempotencyKey.idem_key == key))
    if row is None or row.status != IDEM_FAILED:
        return False
    await s.delete(row)
    await s.flush()
    return True
