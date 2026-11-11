"""MCP 协议层测试：3 个 Server、11 个工具、真实 initialize/list_tools/call_tool。

用的是 MCP SDK 的 in-memory 传输（`create_connected_server_and_client_session`），
走的是**真实 MCP 协议消息**（initialize → tools/list → tools/call），不是直接调函数。
"""
from __future__ import annotations

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

import mcp_servers.aftersales_mcp as aftersales_mcp
import mcp_servers.kb_mcp as kb_mcp
import mcp_servers.order_mcp as order_mcp

ORDER_NO = "ORD20261101000001"


def _text(result) -> dict:
    """从 CallToolResult 里取 JSON 载荷。"""
    if getattr(result, "structuredContent", None):
        return result.structuredContent
    for item in result.content or []:
        text = getattr(item, "text", None)
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"raw": text}
    return {}


async def _names(server) -> list[str]:
    async with create_connected_server_and_client_session(server) as session:
        await session.initialize()
        tools = await session.list_tools()
        return [t.name for t in tools.tools]


@pytest.mark.integration
async def test_three_servers_expose_eleven_tools():
    order_tools = await _names(order_mcp.server)
    as_tools = await _names(aftersales_mcp.server)
    kb_tools = await _names(kb_mcp.server)

    assert sorted(order_tools) == sorted([
        "order.get_order", "order.list_orders", "order.get_payment", "order.get_shipment"])
    assert sorted(as_tools) == sorted([
        "aftersales.get_status", "aftersales.create_request",
        "aftersales.request_intercept", "aftersales.execute_refund",
        "aftersales.sync_ticket"])
    assert sorted(kb_tools) == sorted(["kb.search", "kb.get_document"])

    all_tools = set(order_tools) | set(as_tools) | set(kb_tools)
    assert len(all_tools) == 11
    # 与策略表一一对应（不允许多、不允许少）
    from smartsvc.mcp_client.policy import TOOLS

    assert all_tools == set(TOOLS)


@pytest.mark.integration
async def test_order_tool_over_mcp_protocol():
    async with create_connected_server_and_client_session(order_mcp.server) as session:
        await session.initialize()
        result = await session.call_tool("order.get_order",
                                        {"order_no": ORDER_NO, "user_id": 1})
    assert not result.isError, result
    data = _text(result)
    assert data["order_no"] == ORDER_NO
    assert data["status"] == "delivered"
    assert len(data["items"]) == 2


@pytest.mark.integration
async def test_kb_tool_over_mcp_protocol():
    async with create_connected_server_and_client_session(kb_mcp.server) as session:
        await session.initialize()
        result = await session.call_tool("kb.search",
                                        {"query": "无理由", "user_id": 1, "top_k": 3})
    data = _text(result)
    assert not result.isError
    assert any(i["doc_no"] == "KB-RETURN-001" for i in data["items"])
    assert data["rerank"] is False      # 能力边界如实标注


@pytest.mark.integration
async def test_aftersales_write_tool_returns_error_not_fake_success():
    """对不存在的售后单同步工单：必须返回错误，不得返回伪成功。"""
    async with create_connected_server_and_client_session(aftersales_mcp.server) as session:
        await session.initialize()
        result = await session.call_tool("aftersales.sync_ticket",
                                        {"request_no": "AS-NOT-EXIST", "status": "completed",
                                         "user_id": 1})
    assert result.isError, "不存在的售后单必须报错"
    text = " ".join(getattr(i, "text", "") for i in (result.content or []))
    assert "NOT_FOUND" in text or "不存在" in text


@pytest.mark.integration
async def test_forbidden_order_of_other_user_blocked():
    """越权查他人订单：工具层返回 FORBIDDEN，而不是把别人数据吐出来。"""
    async with create_connected_server_and_client_session(order_mcp.server) as session:
        await session.initialize()
        result = await session.call_tool("order.get_order",
                                        {"order_no": ORDER_NO, "user_id": 999})
    assert result.isError
    text = " ".join(getattr(i, "text", "") for i in (result.content or []))
    assert "FORBIDDEN" in text or "找不到" in text
