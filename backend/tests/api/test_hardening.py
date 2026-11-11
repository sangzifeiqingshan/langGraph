"""最终交付加固测试：KB 文档管理 / 人工接管并发 / SLA。"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest


def _auth(tok):
    return {"Authorization": "Bearer " + tok}


async def _login(client, phone):
    r = await client.post("/api/v1/auth/login",
                          json={"phone": phone, "password": "Passw0rd!"})
    return r.json()["access_token"]


async def _admin(client):
    return await _login(client, "13800000004")


async def _customer(client):
    return await _login(client, "13800000001")


async def _new_conv(client, tok):
    r = await client.post("/api/v1/chat/stream", headers=_auth(tok),
                          json={"message": "你好", "client_msg_id": "init-" + uuid.uuid4().hex[:8]})
    for line in r.text.split("\n"):
        if line.startswith("data:") and "thread_id" in line:
            return json.loads(line[5:])["thread_id"]
    return ""


# ============ KB 文档管理 ============

@pytest.mark.asyncio
async def test_kb_upload_md_and_search(client):
    tok = await _admin(client)
    md = ("# 电池保修政策\n\n"
          "自购买之日起 12 个月内，电池容量衰减超过 30% 可免费更换。\n"
          "人为损坏不在保修范围内。")
    r = await client.post("/api/v1/kb/documents/upload", headers=_auth(tok),
                          files={"file": ("battery-warranty.md", md.encode("utf-8"),
                                          "text/markdown")},
                          data={"title": "电池保修政策", "category": "policy"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chunks"] >= 1 and body["doc_no"].startswith("KB-")

    lst = await client.get("/api/v1/kb/documents", headers=_auth(tok))
    assert any(i["doc_no"] == body["doc_no"] for i in lst.json()["items"])

    s = await client.post("/api/v1/kb/search", headers=_auth(tok),
                          json={"query": "电池保修多久", "top_k": 5})
    assert any("电池" in i["snippet"] for i in s.json()["items"])

    audit = await client.get("/api/v1/admin/audit?limit=5", headers=_auth(tok))
    assert any(a["action"] == "kb.upload" for a in audit.json()["items"])
    # 清理（删除）
    d = await client.delete(f"/api/v1/kb/documents/{body['doc_no']}", headers=_auth(tok))
    assert d.json()["deleted"] is True


@pytest.mark.asyncio
async def test_kb_upload_rejects_type_and_duplicate(client):
    tok = await _admin(client)
    r = await client.post("/api/v1/kb/documents/upload", headers=_auth(tok),
                          files={"file": ("evil.exe", b"MZ...", "application/x-msdownload")})
    assert r.status_code == 403
    r2 = await client.post("/api/v1/kb/documents/upload", headers=_auth(tok),
                           files={"file": ("empty.txt", b"", "text/plain")})
    assert r2.status_code == 403
    md = "# 相同内容文档\n\n这是用于重复上传校验的内容。"
    await client.post("/api/v1/kb/documents/upload", headers=_auth(tok),
                      files={"file": ("a.md", md.encode(), "text/markdown")},
                      data={"title": "A"})
    r3 = await client.post("/api/v1/kb/documents/upload", headers=_auth(tok),
                           files={"file": ("b.md", md.encode(), "text/markdown")},
                           data={"title": "B"})
    assert r3.status_code == 403 and "重复" in r3.json()["error"]["message"]


@pytest.mark.asyncio
async def test_kb_customer_forbidden(client, customer_token):
    r = await client.post("/api/v1/kb/documents/upload", headers=_auth(customer_token),
                          files={"file": ("x.txt", "内容".encode(), "text/plain")})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_kb_archive_and_search_hide(client):
    tok = await _admin(client)
    md = "# 临时政策文档\n\n仅用于归档测试的内容，不应出现在检索结果。"
    up = (await client.post("/api/v1/kb/documents/upload", headers=_auth(tok),
                            files={"file": ("tmp.md", md.encode(), "text/markdown")},
                            data={"title": "临时政策文档"})).json()
    no = up["doc_no"]
    arc = await client.post(f"/api/v1/kb/documents/{no}/archive", headers=_auth(tok))
    assert arc.json()["status"] == "disabled"
    s = await client.post("/api/v1/kb/search", headers=_auth(tok),
                          json={"query": "归档测试", "top_k": 10})
    assert all(i["doc_no"] != no for i in s.json()["items"])


# ============ 人工接管并发安全 ============

@pytest.mark.asyncio
async def test_takeover_conditional_update_single_winner(client):
    """两名客服同时接管同一会话：条件更新保证只有一人成功（409）。"""
    cust = await _customer(client)
    conv = await _new_conv(client, cust)
    sup1, sup2 = await _login(client, "13800000002"), await _login(client, "13800000003")
    results = await asyncio.gather(
        client.post(f"/api/v1/chat/conversations/{conv}/takeover", headers=_auth(sup1), json={}),
        client.post(f"/api/v1/chat/conversations/{conv}/takeover", headers=_auth(sup2), json={}),
    )
    codes = [r.status_code for r in results]
    assert sorted(codes) == [200, 409], codes


@pytest.mark.asyncio
async def test_takeover_requires_permission(client, customer_token):
    r = await client.post("/api/v1/chat/conversations/x/takeover",
                          headers=_auth(customer_token), json={})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_human_takeover_ai_silent_and_agent_reply(client):
    cust = await _customer(client)
    sup = await _login(client, "13800000002")
    conv = await _new_conv(client, cust)

    await client.post("/api/v1/chat/stream", headers=_auth(cust),
                      json={"message": "我要转人工客服", "conversation_id": conv,
                            "client_msg_id": "h-" + uuid.uuid4().hex[:8]})
    # AI 静默：人工模式下回复固定话术
    r = await client.post("/api/v1/chat/stream", headers=_auth(cust),
                          json={"message": "订单 ORD20261101000001 到哪了",
                                "conversation_id": conv,
                                "client_msg_id": "h2-" + uuid.uuid4().hex[:8]})
    assert "暂停自动回复" in r.text
    # 人工回复可见（role=agent）
    await client.post(f"/api/v1/chat/conversations/{conv}/agent-reply",
                      headers=_auth(sup), json={"content": "人工客服已接入"})
    msgs = await client.get(f"/api/v1/chat/conversations/{conv}/messages", headers=_auth(cust))
    assert "agent" in [m["role"] for m in msgs.json()["items"]]
    # 恢复 AI
    r2 = await client.post(f"/api/v1/chat/conversations/{conv}/resume-ai",
                           headers=_auth(sup), json={})
    assert r2.json()["status"] == "active"


# ============ 工单 SLA ============

@pytest.mark.asyncio
async def test_ticket_sla_fields_and_stats(client):
    tok = await _admin(client)
    r = await client.post("/api/v1/tickets", headers=_auth(tok),
                          json={"title": "SLA 验证工单", "priority": "urgent",
                                "description": "2 小时 SLA"})
    no = r.json()["ticket_no"]
    assert r.json()["sla_due_at"] is not None
    stats = await client.get("/api/v1/tickets/sla/stats", headers=_auth(tok))
    assert stats.status_code == 200
    assert "overdue" in stats.json() and "due_soon" in stats.json()
