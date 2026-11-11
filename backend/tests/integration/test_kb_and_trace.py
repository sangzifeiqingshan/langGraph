"""知识库检索与执行轨迹集成测试。"""
from __future__ import annotations

import pytest

from tests.conftest import auth

ORDER_NO = "ORD20261101000001"


@pytest.mark.integration
async def test_kb_search_returns_effective_doc(client, customer_token):
    r = await client.post("/api/v1/kb/search", headers=auth(customer_token),
                          json={"query": "无理由", "top_k": 5})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["items"], body
    assert any(i["doc_no"] == "KB-RETURN-001" for i in body["items"])
    # 如实标注检索能力边界
    # 优化轮升级：hybrid_rrf（关键词 2-gram + sqlite-vec 向量 RRF）
    assert body["retrieval"] == "hybrid_rrf"
    assert body["rerank"] is False


@pytest.mark.integration
async def test_kb_search_no_match_returns_empty_not_random(client, customer_token):
    """D-26 回归：查不到时必须返回空列表，不得退化成任意文档。"""
    r = await client.post("/api/v1/kb/search", headers=auth(customer_token),
                          json={"query": "量子力学不确定性原理", "top_k": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == []
    # 优化轮：degraded 为列表（可叠加 vector_unavailable 等原因）
    assert "no_match" in body.get("degraded", [])


@pytest.mark.integration
async def test_kb_get_document(client, customer_token):
    r = await client.get("/api/v1/kb/documents/KB-RETURN-001", headers=auth(customer_token))
    assert r.status_code == 200
    body = r.json()
    assert "无理由退货" in body["content"]
    assert body["version"] == 1


@pytest.mark.integration
async def test_agent_run_trace_written(client, customer_token, supervisor_token):
    """图运行后 agent_runs 落库，且 tool_calls 记录两次工具调用。"""
    r = await client.post("/api/v1/agent/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "refund_only", "reason_code": "no_reason",
        "scope": "item", "quantity": 1, "order_item_id": 2,
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    assert r.json()["status"] == "completed"

    r = await client.get(f"/api/v1/admin/runs/{run_id}", headers=auth(supervisor_token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("run_id") == run_id
    assert body["status"] == "succeeded"
    tools = {c["tool"] for c in body["tool_calls"]}
    assert "order.get_order" in tools
    assert "aftersales.execute_refund" in tools


@pytest.mark.integration
async def test_agent_interrupt_trace_marked(client, customer_token, supervisor_token):
    """中断的 run 轨迹状态必须是 interrupted，而不是 succeeded。"""
    r = await client.post("/api/v1/agent/aftersales", headers=auth(customer_token), json={
        "order_no": ORDER_NO, "type": "refund_only", "reason_code": "no_reason",
        "scope": "item", "quantity": 1, "order_item_id": 1,
    })
    body = r.json()
    assert body["status"] == "interrupted"
    r = await client.get(f"/api/v1/admin/runs/{body['run_id']}", headers=auth(supervisor_token))
    assert r.json()["status"] == "interrupted"
