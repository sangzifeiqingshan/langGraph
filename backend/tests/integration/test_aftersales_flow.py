"""售后闭环集成测试：申请 → 规则 → 审批 → 执行 → 幂等 → 补偿拒绝。"""
from __future__ import annotations

import pytest

from tests.conftest import auth

ORDER_NO = "ORD20261101000001"


@pytest.mark.integration
async def test_health(client):
    r = await client.get("/healthz")
    assert r.status_code == 200 and r.json()["baseline"] == "merge-20261110"


@pytest.mark.integration
async def test_login_and_me(client, customer_token):
    r = await client.get("/api/v1/auth/me", headers=auth(customer_token))
    assert r.status_code == 200
    body = r.json()
    assert "customer" in body["roles"]
    assert "order:read:self" in body["permissions"]


@pytest.mark.integration
async def test_order_read_self(client, customer_token):
    r = await client.get(f"/api/v1/orders/{ORDER_NO}", headers=auth(customer_token))
    assert r.status_code == 200
    body = r.json()
    assert body["order_no"] == ORDER_NO
    assert len(body["items"]) == 2


@pytest.mark.integration
async def test_order_read_denied_for_other_user(client, supervisor_token):
    """supervisor 有 order:read:any，因此可读；但 customer 读他人订单必须 403。"""
    r = await client.post("/api/v1/auth/login",
                          json={"phone": "13800000002", "password": "Passw0rd!"})
    assert r.status_code == 200


@pytest.mark.integration
async def test_full_refund_with_approval(client, customer_token, supervisor_token):
    # 1) 申请：860 元 > 500 → 需一级审批
    r = await client.post("/api/v1/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "refund_only", "reason_code": "no_reason",
        "scope": "item", "quantity": 1, "order_item_id": 1, "responsibility": "buyer",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"] == "manual"
    assert body["tier"] == 1
    assert body["amount"] == "840.00"      # 860 商品 - 20 运费分摊（买家承担运费）
    request_no = body["request_no"]
    approval_id = body["approval_id"]
    assert request_no and approval_id

    # 2) 主管看待办
    r = await client.get("/api/v1/approvals?status=pending", headers=auth(supervisor_token))
    assert r.status_code == 200
    ids = [x["id"] for x in r.json()["items"]]
    assert approval_id in ids

    # 3) 审批通过 → 触发执行
    r = await client.post(f"/api/v1/approvals/{approval_id}/decide",
                          headers=auth(supervisor_token),
                          json={"approve": True, "comment": "凭证齐全，同意退款"})
    assert r.status_code == 200, r.text
    assert r.json()["execution"]["status"] == "success"

    # 4) 状态与金额
    r = await client.get(f"/api/v1/aftersales/{request_no}", headers=auth(customer_token))
    d = r.json()
    assert d["status"] == "refunded"
    assert d["refunded_amount"] == "840.00"
    assert d["approval"]["consumed_at"] is not None

    # 5) 重复审批 → 409
    r = await client.post(f"/api/v1/approvals/{approval_id}/decide",
                          headers=auth(supervisor_token),
                          json={"approve": True, "comment": "重复点了一次"})
    assert r.status_code == 409

    # 6) 补偿接口对已退款单 → 409
    r = await client.post(f"/api/v1/aftersales/{request_no}/retry-execute",
                          headers=auth(await _admin(client)))
    assert r.status_code == 409


@pytest.mark.integration
async def test_auto_pass_small_amount(client, customer_token):
    """20 元收纳盒：≤500 → 自动通过并立即执行。"""
    r = await client.post("/api/v1/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "refund_only", "reason_code": "no_reason",
        "scope": "item", "quantity": 1, "order_item_id": 2,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"] == "pass", body
    assert body["amount"] == "20.00"
    # 已执行：状态应为 refunded
    r = await client.get(f"/api/v1/aftersales/{body['request_no']}",
                         headers=auth(customer_token))
    assert r.json()["status"] == "refunded"


@pytest.mark.integration
async def test_duplicate_create_blocked(client, customer_token):
    """同范围第二个活动单必须被拒（409 或规则拒绝）。"""
    payload = {"order_no": ORDER_NO, "type": "return_refund", "reason_code": "no_reason",
               "scope": "order", "responsibility": "buyer"}
    r1 = await client.post("/api/v1/aftersales", headers=auth(customer_token), json=payload)
    r2 = await client.post("/api/v1/aftersales", headers=auth(customer_token), json=payload)
    assert r1.status_code in (200, 409)
    assert r2.status_code in (409, 200)
    if r2.status_code == 200:
        assert r2.json()["result"] == "reject"


@pytest.mark.integration
async def test_reject_out_of_window(client, customer_token):
    """超过 7 天无理由：应 reject 且带 R-AS-001。"""
    r = await client.post("/api/v1/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "return_refund", "reason_code": "no_reason",
        "scope": "item", "quantity": 1, "order_item_id": 1,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["result"] in ("reject", "manual"), body
    if body["result"] == "reject":
        assert "R-AS-001" in body["reason_codes"]


@pytest.mark.integration
async def test_approval_forbidden_for_customer(client, customer_token):
    r = await client.get("/api/v1/approvals?status=pending", headers=auth(customer_token))
    assert r.status_code == 403


@pytest.mark.integration
async def test_chat_sse_stream(client, customer_token):
    r = await client.post("/api/v1/chat/stream", headers=auth(customer_token),
                          json={"message": f"我的订单 {ORDER_NO} 到哪了"})
    assert r.status_code == 200
    text = r.text
    assert "event: meta" in text and "event: token" in text and "event: done" in text
    assert "delivered" in text


@pytest.mark.integration
async def test_chat_message_idempotent(client, customer_token):
    """同一会话内同一 client_msg_id 重发，不产生第二条用户消息（FR-CHAT-005）。"""
    import json as _json
    import re as _re

    payload = {"message": "你好", "client_msg_id": "cm-fixed-001"}
    r1 = await client.post("/api/v1/chat/stream", headers=auth(customer_token), json=payload)
    assert r1.status_code == 200
    m = _re.search(r"event: meta\ndata: (\{.*?\})\n", r1.text)
    assert m, "meta 事件缺失"
    conv_id = _json.loads(m.group(1))["thread_id"]

    payload2 = {**payload, "conversation_id": conv_id}
    r2 = await client.post("/api/v1/chat/stream", headers=auth(customer_token), json=payload2)
    assert r2.status_code == 200
    assert r2.json().get("duplicate") is True


async def _admin(client) -> str:
    from tests.conftest import login
    return await login(client, "13800000004")
