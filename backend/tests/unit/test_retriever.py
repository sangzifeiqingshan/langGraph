"""retriever 混合检索测试：关键词召回 + RRF 融合 + 向量降级（无 embedding key）。
真实 embedding 联调 NOT_EXECUTED（无外部 key）。"""
from __future__ import annotations

import pytest

from smartsvc.infra.retriever import HybridRetriever


@pytest.mark.asyncio
async def test_keyword_recall_hits_seeded_doc():
    r = HybridRetriever()
    out = await r.keyword_recall("无理由退货", top_k=5)
    assert any("七日" in x.title or "退" in x.title for x in out), out
    assert all("keyword" in x.sources for x in out)


@pytest.mark.asyncio
async def test_retrieve_degrades_to_keyword_without_embedding_key():
    r = HybridRetriever()   # db_path=None → 向量路径未启用
    d = await r.retrieve("无理由退货", top_k=3)
    assert d["items"], "关键词召回应有命中"
    assert "vector_unavailable" in d["degraded"], "应如实标注向量不可用"
    assert all("keyword" in i["sources"] for i in d["items"])


@pytest.mark.asyncio
async def test_retrieve_no_match_reports_degraded():
    r = HybridRetriever()
    d = await r.retrieve("量子纠缠和薛定谔的猫完全无关的查询xyzzy", top_k=3)
    assert d["items"] == []
    assert "vector_unavailable" in d["degraded"]
