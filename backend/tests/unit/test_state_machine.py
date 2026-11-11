"""售后状态机测试：图 / ALLOWED / 重试准入三处一致。"""
from __future__ import annotations

import pytest

from smartsvc.constants import (
    ACTIVE_AFTERSALES_STATUS,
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
    NON_ACTIVE_AFTERSALES_STATUS,
)
from smartsvc.domain.aftersales import state_machine as sm


def test_all_statuses_declared():
    assert len(AFTERSALES_STATUSES) == 12
    assert len(set(AFTERSALES_STATUSES)) == 12
    assert set(AFTERSALES_STATUSES) == set(sm.ALLOWED) | sm.TERMINAL


def test_active_and_non_active_are_complement():
    """BR-AS-011 与 04 唯一索引谓词必须互补（P0-03 配套）。"""
    assert set(ACTIVE_AFTERSALES_STATUS) | set(NON_ACTIVE_AFTERSALES_STATUS) == set(AFTERSALES_STATUSES)
    assert not (set(ACTIVE_AFTERSALES_STATUS) & set(NON_ACTIVE_AFTERSALES_STATUS))


def test_every_state_has_exit_except_terminal():
    for st in AFTERSALES_STATUSES:
        if st in sm.TERMINAL:
            assert sm.ALLOWED.get(st, frozenset()) == frozenset()
        else:
            assert sm.ALLOWED.get(st), f"{st} 没有出口"


def test_every_state_reachable():
    """除入口 pending_review 外，每个状态都必须能从某个状态进入。"""
    reachable = {AS_PENDING_REVIEW}
    for _ in range(10):
        for src, dsts in sm.ALLOWED.items():
            if src in reachable:
                reachable |= dsts
    assert reachable == set(AFTERSALES_STATUSES)


@pytest.mark.parametrize("src,dst", sm.transitions())
def test_declared_edges_are_allowed(src, dst):
    assert sm.can_transition(src, dst)


def test_approved_can_go_back_to_pending_review():
    """P1-03：重决策路径必须合法。"""
    assert sm.can_transition(AS_APPROVED, AS_PENDING_REVIEW)


def test_rejected_cannot_go_back_to_pending_review():
    """驳回后再申请 = 新建售后单，不是状态转移。"""
    assert not sm.can_transition(AS_REJECTED, AS_PENDING_REVIEW)


@pytest.mark.parametrize("bad", [
    (AS_PENDING_REVIEW, AS_REFUNDING),
    (AS_PENDING_REVIEW, AS_CLOSED),
    (AS_REFUNDED, AS_REFUNDING),
    (AS_CANCELLED, AS_APPROVED),
    (AS_CLOSED, AS_APPROVED),
])
def test_illegal_transitions(bad):
    with pytest.raises(sm.IllegalStateTransition):
        sm.assert_transition(*bad)


def test_refund_only_happy_path_is_walkable():
    path = [AS_PENDING_REVIEW, AS_APPROVED, AS_REFUNDING, AS_REFUNDED, AS_COMPLETED, AS_CLOSED]
    for a, b in zip(path, path[1:]):  # noqa: B905  路径遍历，故意不等长
        sm.assert_transition(a, b)


def test_intercept_path_is_walkable():
    path = [AS_PENDING_REVIEW, AS_APPROVED, AS_WAITING_INTERCEPT, AS_APPROVED, AS_REFUNDING]
    for a, b in zip(path, path[1:]):  # noqa: B905  路径遍历，故意不等长
        sm.assert_transition(a, b)
    sm.assert_transition(AS_WAITING_INTERCEPT, AS_REJECTED)


def test_return_flow_is_walkable():
    path = [AS_APPROVED, AS_WAITING_RETURN, AS_WAITING_INSPECT, AS_REFUNDING]
    for a, b in zip(path, path[1:]):  # noqa: B905  路径遍历，故意不等长
        sm.assert_transition(a, b)
    sm.assert_transition(AS_WAITING_INSPECT, AS_REJECTED)


def test_execution_failed_recovery_paths():
    sm.assert_transition(AS_REFUNDING, AS_EXECUTION_FAILED)
    sm.assert_transition(AS_EXECUTION_FAILED, AS_REFUNDING)
    sm.assert_transition(AS_EXECUTION_FAILED, AS_REFUNDED)


def test_cancel_allowed_only_in_early_states():
    assert sm.can_cancel(AS_PENDING_REVIEW)
    assert sm.can_cancel(AS_APPROVED)
    assert not sm.can_cancel(AS_REFUNDING)
    assert not sm.can_cancel(AS_REFUNDED)


@pytest.mark.parametrize("idem,expected", [
    (None, True),
    ("failed", True),
    ("unknown", False),          # 结果未知禁止重试（P1-01）
    ("processing", False),
    ("success", False),
])
def test_retry_execute_gate(idem, expected):
    ok, _ = sm.can_retry_execute(AS_EXECUTION_FAILED, idem)
    assert ok is expected


def test_retry_execute_only_for_execution_failed():
    ok, code = sm.can_retry_execute(AS_REFUNDED, "failed")
    assert not ok and code == "NOT_EXECUTION_FAILED"
