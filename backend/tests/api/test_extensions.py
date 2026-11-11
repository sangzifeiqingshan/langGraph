"""前端产品化新增接口测试（订单列表/统计/会话列表/KB 文档/用户列表）。"""
from __future__ import annotations

import pytest

from tests.conftest import auth


@pytest.mark.integration
async def test_dashboard_stats(client, supervisor_token):
    d = await client.get("/api/v1/stats/dashboard", headers=auth(supervisor_token))
    assert d.status_code == 200
    body = d.json()
    for key in ("today_chats", "pending_aftersales", "pending_approvals",
                "ai_auto_rate", "recent_orders", "recent_aftersales", "recent_chats"):
        assert key in body, key
    assert isinstance(body["recent_orders"], list)


@pytest.mark.integration
async def test_analytics(client, supervisor_token):
    d = await client.get("/api/v1/stats/analytics?days=7", headers=auth(supervisor_token))
    assert d.status_code == 200
    body = d.json()
    assert len(body["trend"]["chats"]) == 7
    assert "agent_runs" in body and "tools" in body and "refunds" in body


@pytest.mark.integration
async def test_order_list_pagination(client, supervisor_token):
    d = await client.get("/api/v1/orders?limit=1", headers=auth(supervisor_token))
    assert d.status_code == 200
    body = d.json()
    assert body["total"] >= 1 and len(body["items"]) == 1
    assert "order_no" in body["items"][0]


@pytest.mark.integration
async def test_order_list_customer_only_own(client, customer_token):
    d = await client.get("/api/v1/orders", headers=auth(customer_token))
    assert d.status_code == 200
    assert all("ORD" in i["order_no"] for i in d.json()["items"])


@pytest.mark.integration
async def test_conversation_list(client, supervisor_token):
    d = await client.get("/api/v1/chat/conversations", headers=auth(supervisor_token))
    assert d.status_code == 200
    assert isinstance(d.json()["items"], list)


@pytest.mark.integration
async def test_kb_documents(client, customer_token):
    d = await client.get("/api/v1/kb/documents", headers=auth(customer_token))
    assert d.status_code == 200
    items = d.json()["items"]
    assert any(i["doc_no"] == "KB-RETURN-001" for i in items)


@pytest.mark.integration
async def test_admin_users_requires_permission(client, customer_token, supervisor_token):
    r = await client.get("/api/v1/admin/users", headers=auth(customer_token))
    assert r.status_code == 403
    r = await client.get("/api/v1/admin/users", headers=auth(supervisor_token))
    assert r.status_code == 200
    assert any(u["phone"] == "13800000001" for u in r.json()["items"])
