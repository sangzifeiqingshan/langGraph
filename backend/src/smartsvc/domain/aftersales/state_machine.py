"""售后单状态机（04 §8.1 的唯一实现）。

图、ALLOWED、CHECK 三处必须同源；本模块是代码层面的唯一事实源，
数据库 CHECK 与 04 §8.1 的 ALLOWED 表都必须与这里逐条一致。
"""
from __future__ import annotations

from smartsvc.constants import (
    AFTERSALES_STATUSES,
    AS_APPROVED,
    AS_CANCELLED,
    AS_CLOSED,
    AS_COMPLETED,
    AS_EXECUTION_FAILED,
    AS_PENDING_REVIEW,
    AS_REFUNDED,
    AS_REFUNDING,
    AS_REJECTED,
    AS_WAITING_INSPECT,
    AS_WAITING_INTERCEPT,
    AS_WAITING_RETURN,
)

# 与 04 §8.1 的 ALLOWED 逐条对应：
# - 含 approved -> pending_review（快照失效重决策）
# - 不含 rejected -> pending_review（驳回后再申请 = 新建售后单）
# - 含 waiting_intercept 两个方向
ALLOWED: dict[str, frozenset[str]] = {
    AS_PENDING_REVIEW:   frozenset({AS_APPROVED, AS_REJECTED, AS_CANCELLED}),
    AS_APPROVED:         frozenset({AS_PENDING_REVIEW, AS_WAITING_INTERCEPT,
                                   AS_WAITING_RETURN, AS_REFUNDING, AS_CANCELLED}),
    AS_WAITING_INTERCEPT: frozenset({AS_APPROVED, AS_REJECTED}),
    AS_REFUNDING:        frozenset({AS_REFUNDED, AS_EXECUTION_FAILED}),
    AS_EXECUTION_FAILED: frozenset({AS_REFUNDING, AS_REFUNDED}),
    AS_REFUNDED:         frozenset({AS_COMPLETED}),
    AS_COMPLETED:        frozenset({AS_CLOSED}),
    AS_WAITING_RETURN:   frozenset({AS_WAITING_INSPECT, AS_CANCELLED}),
    AS_WAITING_INSPECT:  frozenset({AS_REFUNDING, AS_REJECTED}),
    # rejected / cancelled / closed 为终态
}

TERMINAL: frozenset[str] = frozenset({AS_REJECTED, AS_CANCELLED, AS_CLOSED})

# 驳回后允许新建售后单的状态（BR-AS-012）
REAPPLY_ALLOWED_FROM: frozenset[str] = frozenset({AS_REJECTED, AS_CANCELLED, AS_COMPLETED, AS_CLOSED})


class IllegalStateTransition(Exception):
    def __init__(self, current: str, target: str):
        super().__init__(f"非法状态转移: {current} -> {target}")
        self.current = current
        self.target = target


def ensure_known(status: str) -> str:
    if status not in AFTERSALES_STATUSES:
        raise IllegalStateTransition(status, "<unknown>")
    return status


def can_transition(current: str, target: str) -> bool:
    ensure_known(current)
    if target not in AFTERSALES_STATUSES:
        return False
    return target in ALLOWED.get(current, frozenset())


def assert_transition(current: str, target: str) -> None:
    if not can_transition(current, target):
        raise IllegalStateTransition(current, target)


def is_terminal(status: str) -> bool:
    return status in TERMINAL


def can_cancel(status: str) -> bool:
    """仅 pending_review / approved / waiting_return 可撤销（01 §5.5 FR-AS-009）。"""
    return status in (AS_PENDING_REVIEW, AS_APPROVED, AS_WAITING_RETURN)


def can_retry_execute(status: str, idem_status: str | None) -> tuple[bool, str]:
    """补偿接口准入（03 §12.6.3）：只对 failed 且对账确认无退款开放。"""
    if status != AS_EXECUTION_FAILED:
        return False, "NOT_EXECUTION_FAILED"
    if idem_status == "unknown":
        return False, "RESULT_UNKNOWN_NEEDS_RECONCILIATION"
    if idem_status == "processing":
        return False, "OPERATION_IN_PROGRESS"
    if idem_status == "success":
        return False, "ALREADY_SUCCEEDED"
    return True, "OK"


def transitions() -> list[tuple[str, str]]:
    """完整边集合，供状态机测试与文档比对使用。"""
    return [(src, dst) for src, dsts in ALLOWED.items() for dst in sorted(dsts)]
