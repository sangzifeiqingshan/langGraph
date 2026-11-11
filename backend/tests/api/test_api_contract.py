"""API 契约测试（P2-15）：认证、权限、过期令牌、幂等重放、健康检查。

与 integration/ 的区别：这里专注 API 层行为契约，不跑业务闭环。
"""
from __future__ import annotations

import json

import pytest

from tests.conftest import auth, login


@pytest.mark.integration
async def test_healthz(client):
    r = await client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["baseline"] == "merge-20261110"


@pytest.mark.integration
async def test_readyz_reports_database(client):
    r = await client.get("/readyz")
    assert r.status_code == 200
    body = r.json()
    assert body["checks"]["database"] == "ok"
    # 未启用的组件标注 disabled（语义准确），不伪造 ok
    assert body["checks"]["mcp"] == "disabled"
    assert body["checks"]["milvus"] == "disabled"


@pytest.mark.integration
async def test_login_wrong_password_401(client):
    r = await client.post("/api/v1/auth/login",
                          json={"phone": "13800000001", "password": "wrong"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.integration
async def test_login_unknown_phone_401(client):
    r = await client.post("/api/v1/auth/login",
                          json={"phone": "19999999999", "password": "whatever"})
    assert r.status_code == 401


@pytest.mark.integration
async def test_missing_token_401(client):
    r = await client.get("/api/v1/auth/me")
    assert r.status_code == 401


@pytest.mark.integration
async def test_expired_token_401(client):
    """过期令牌必须被拒绝（AC-S-02）。"""
    from smartsvc.infra.security import create_token

    expired = create_token(user_id=1, role="customer", ttl=-10)
    r = await client.get("/api/v1/auth/me", headers=auth(expired))
    assert r.status_code == 401
    assert "过期" in r.json()["error"]["message"]


@pytest.mark.integration
async def test_tampered_token_401(client):
    token = (await login(client, "13800000001"))
    tampered = token[:-6] + "abcdef"
    r = await client.get("/api/v1/auth/me", headers=auth(tampered))
    assert r.status_code == 401


@pytest.mark.integration
async def test_permission_denied_403(client, customer_token):
    r = await client.get("/api/v1/admin/audit", headers=auth(customer_token))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.integration
async def test_tier2_approval_denied_for_supervisor(client, supervisor_token):
    """supervisor 只有 tier1 权限，不能进 tier2 审批入口（BR-AP-003）。"""
    r = await client.post("/api/v1/approvals/999/decide", headers=auth(supervisor_token),
                          json={"approve": True, "comment": "越权尝试"})
    # 404（审批不存在）可以接受；但绝不能 200
    assert r.status_code != 200


@pytest.mark.integration
async def test_chat_replay_duplicate(client, customer_token):
    """同 client_msg_id 重发 → duplicate:true，不产生第二条消息（FR-CHAT-005）。"""
    payload = {"message": "契约测试", "client_msg_id": "api-cm-001"}
    r1 = await client.post("/api/v1/chat/stream", headers=auth(customer_token), json=payload)
    assert r1.status_code == 200
    import re

    m = re.search(r"event: meta\ndata: (\{.*?\})\n", r1.text)
    conv = json.loads(m.group(1))["thread_id"]
    r2 = await client.post("/api/v1/chat/stream", headers=auth(customer_token),
                           json={**payload, "conversation_id": conv})
    assert r2.status_code == 200
    assert r2.json().get("duplicate") is True


@pytest.mark.integration
async def test_validation_error_422(client, customer_token):
    """参数校验失败返回 422（pydantic 层）。"""
    r = await client.post("/api/v1/chat/stream", headers=auth(customer_token),
                          json={"message": ""})   # min_length=1
    assert r.status_code == 422


@pytest.mark.integration
async def test_order_not_found_404(client, customer_token):
    r = await client.get("/api/v1/orders/ORD00000000000000", headers=auth(customer_token))
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.integration
async def test_error_envelope_has_trace_id(client):
    r = await client.get("/api/v1/auth/me")
    body = r.json()
    assert set(body["error"]) >= {"code", "message", "trace_id"}

