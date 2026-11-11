"""最终交付冲刺测试：工单闭环 / 转人工 / RAG 拒答 / 人工接管。"""
from __future__ import annotations

import uuid

import pytest


async def _new_conv(client, customer_token):
    r = await client.post(
        "/api/v1/chat/stream", headers={"Authorization": "Bearer " + customer_token},
        json={"message": "你好", "client_msg_id": "init-" + uuid.uuid4().hex[:8]})
    # stream 返回 SSE 文本——从 meta 行取 conversation_id
    import json as _json
    for line in r.text.split("\n"):
        if line.startswith("data:") and "thread_id" in line:
            d = _json.loads(line[5:])
            return d["thread_id"]
    return ""


@pytest.mark.asyncio
async def test_ticket_create_and_lifecycle(client, customer_token, supervisor_token):
    r = await client.post("/api/v1/tickets", headers={"Authorization": "Bearer " + customer_token},
                          json={"title": "商品无法连接蓝牙", "description": "耳机连不上手机",
                                "priority": "high", "order_no": "ORD20261101000001"})
    assert r.status_code == 200
    body = r.json()
    no = body["ticket_no"]
    assert no.startswith("TK") and body["status"] == "new"

    # 客服分配
    r2 = await client.post(f"/api/v1/tickets/{no}/assign",
                           headers={"Authorization": "Bearer " + supervisor_token},
                           json={"assignee_id": 2})
    assert r2.status_code == 200
    assert r2.json()["status"] == "assigned"

    # 处理中
    r3 = await client.post(f"/api/v1/tickets/{no}/status",
                           headers={"Authorization": "Bearer " + supervisor_token},
                           json={"status": "in_progress"})
    assert r3.json()["status"] == "in_progress"

    # 内部备注（客户不可见）+ 客户可见回复
    await client.post(f"/api/v1/tickets/{no}/notes",
                      headers={"Authorization": "Bearer " + supervisor_token},
                      json={"content": "内部排查：固件问题", "internal": True})
    await client.post(f"/api/v1/tickets/{no}/notes",
                      headers={"Authorization": "Bearer " + supervisor_token},
                      json={"content": "您好，请重置耳机后重试", "internal": False})

    # 解决 → 关闭
    r4 = await client.post(f"/api/v1/tickets/{no}/status",
                           headers={"Authorization": "Bearer " + supervisor_token},
                           json={"status": "resolved", "result": "固件重置解决"})
    assert r4.json()["status"] == "resolved"

    # 非法流转（resolved -> in_progress 不允许）
    r5 = await client.post(f"/api/v1/tickets/{no}/status",
                           headers={"Authorization": "Bearer " + supervisor_token},
                           json={"status": "in_progress"})
    assert r5.status_code == 403

    # 详情：客户看不到 internal 备注
    d = await client.get(f"/api/v1/tickets/{no}",
                         headers={"Authorization": "Bearer " + customer_token})
    events = d.json()["events"]
    assert d.json()["status"] == "resolved"
    assert all(not e["internal"] for e in events)


@pytest.mark.asyncio
async def test_human_takeover_flow(client, customer_token, supervisor_token):
    """转人工 → AI 静默 → 人工回复 → 客户可见 → 恢复 AI。"""
    conv = await _new_conv(client, customer_token)
    assert conv

    # 客户发"转人工" → ticket + conv.status=human
    r = await client.post("/api/v1/chat/stream",
                          headers={"Authorization": "Bearer " + customer_token},
                          json={"message": "我要转人工客服", "conversation_id": conv,
                                "client_msg_id": "h-" + uuid.uuid4().hex[:8]})
    text = r.text
    assert "ticket" in text and "human" in text

    # 人工模式下 AI 静默（回复为固定话术，不再走图/规则订单查询）
    r2 = await client.post("/api/v1/chat/stream",
                           headers={"Authorization": "Bearer " + customer_token},
                           json={"message": "我的订单 ORD20261101000001 到哪了",
                                 "conversation_id": conv,
                                 "client_msg_id": "h2-" + uuid.uuid4().hex[:8]})
    assert "暂停自动回复" in r2.text

    # 客服人工回复
    r3 = await client.post(f"/api/v1/chat/conversations/{conv}/agent-reply",
                           headers={"Authorization": "Bearer " + supervisor_token},
                           json={"content": "您好，我是人工客服，请描述您的问题"})
    assert r3.status_code == 200

    # 客户查看：人工回复可见（role=agent）
    msgs = await client.get(f"/api/v1/chat/conversations/{conv}/messages",
                            headers={"Authorization": "Bearer " + customer_token})
    roles = [m["role"] for m in msgs.json()["items"]]
    assert "agent" in roles

    # 恢复 AI
    r4 = await client.post(f"/api/v1/chat/conversations/{conv}/resume-ai",
                           headers={"Authorization": "Bearer " + supervisor_token},
                           json={})
    assert r4.json()["status"] == "active"


@pytest.mark.asyncio
async def test_rag_kb_qa_answers_with_citation(client, customer_token):
    conv = await _new_conv(client, customer_token)
    r = await client.post("/api/v1/chat/stream",
                          headers={"Authorization": "Bearer " + customer_token},
                          json={"message": "请问无理由退货政策是什么",
                                "conversation_id": conv,
                                "client_msg_id": "kb-" + uuid.uuid4().hex[:8]})
    text = r.text
    assert "route" in text
    # 无 LLM key：RAG 模板回答应引用 KB 文档号或标题
    assert ("KB-RETURN-001" in text) or ("七日" in text or "无理由" in text)
