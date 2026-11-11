"""Tool Gateway 测试：策略红线、执行身份、重试分类、审计落库。"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select

from smartsvc.infra.db.session import session_scope
from smartsvc.mcp_client import gateway, policy
from smartsvc.mcp_client.gateway import (
    ToolContext,
    ToolNotSent,
    ToolResultUnknown,
    ToolTimeout,
)
from smartsvc.mcp_client.policy import TOOLS, ToolPolicy, assert_policies_consistent
from smartsvc.models import ToolCall


def test_policies_are_consistent():
    """11 个工具 + 写操作重试红线。"""
    assert_policies_consistent()
    assert len(TOOLS) == 11


def test_all_policies_have_handlers():
    from smartsvc.mcp_client import registered

    assert set(registered()) == set(TOOLS)


@pytest.mark.asyncio
async def test_unknown_tool_rejected():
    ctx = ToolContext(user_id=1)
    with pytest.raises(policy.ToolNotFound):
        await gateway.call("order.not_exist", {}, ctx)


@pytest.mark.asyncio
async def test_refund_requires_system_identity():
    """用户会话身份不得调用退款工具（02 §10.2）。"""
    ctx = ToolContext(user_id=1, identity="user_session")
    with pytest.raises(policy.ToolForbidden):
        await gateway.call("aftersales.execute_refund",
                           {"request_id": 1, "amount": "1.00"}, ctx)


@pytest.mark.asyncio
async def test_read_tool_retries_when_not_sent(monkeypatch):
    """请求未发出 → 允许按策略重试一次（P1-02）。"""
    calls = {"n": 0}

    async def flaky(ctx, args):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ToolNotSent("connect refused")
        return {"ok": True, "attempt": calls["n"]}

    monkeypatch.setitem(gateway._HANDLERS, "order.get_order", flaky)
    ctx = ToolContext(user_id=1)
    out = await gateway.call("order.get_order", {"order_no": "ORD1"}, ctx)
    assert out["ok"] is True and calls["n"] == 2


@pytest.mark.asyncio
async def test_write_tool_does_not_retry(monkeypatch):
    """写操作 retry=0：一次就失败，不得重试。"""
    calls = {"n": 0}

    async def flaky(ctx, args):
        calls["n"] += 1
        raise ToolNotSent("connect refused")

    monkeypatch.setitem(gateway._HANDLERS, "aftersales.create_request", flaky)
    ctx = ToolContext(user_id=1)
    with pytest.raises(ToolTimeout):
        await gateway.call("aftersales.create_request", {"order_no": "ORD1"}, ctx)
    assert calls["n"] == 1, "写操作不应重试"


@pytest.mark.asyncio
async def test_timeout_marks_result_unknown_and_no_retry(monkeypatch):
    """超时 = 响应丢失 → 结果未知，禁止重试（03 §13.3）。"""
    monkeypatch.setitem(policy.TOOLS, "order.get_payment",
                        ToolPolicy("order.get_payment", timeout_s=0.05, retry=2))
    calls = {"n": 0}

    async def slow(ctx, args):
        calls["n"] += 1
        await asyncio.sleep(0.2)
        return {}

    monkeypatch.setitem(gateway._HANDLERS, "order.get_payment", slow)
    ctx = ToolContext(user_id=1)
    with pytest.raises(ToolResultUnknown):
        await gateway.call("order.get_payment", {"order_no": "ORD1"}, ctx)
    assert calls["n"] == 1, "超时不得重试"


@pytest.mark.asyncio
async def test_audit_rows_written_with_trace():
    ctx = ToolContext(user_id=1, run_id="run-audit-1")
    async with session_scope() as s:
        before = await s.scalar(select(func.count()).select_from(ToolCall))
    try:
        await gateway.call("kb.search", {"query": "无理由"}, ctx)
    except Exception:  # noqa: BLE001
        pass
    async with session_scope() as s:
        after = await s.scalar(select(func.count()).select_from(ToolCall))
        row = await s.scalar(select(ToolCall).where(ToolCall.run_id == "run-audit-1"))
    assert after == before + 1
    assert row is not None and row.tool_name == "kb.search"
    assert row.trace_id
