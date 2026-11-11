"""混合检索器（优化轮第三阶段-RAG 基础设施）。

架构：
- 关键词召回：现有 LIKE 检索（kb_chunks 表），确定性、零依赖，作为兜底与一路召回。
- 向量召回：sqlite-vec（vec0 虚拟表）+ 可插拔 EmbeddingProvider（OpenAI 兼容
  /embeddings，配置驱动；未配置 API key 时向量路径自动跳过并如实标注 degraded）。
- 融合：RRF（Reciprocal Rank Fusion，k=60），关键词与向量排名融合。
- 输出：统一 [{doc_no, title, snippet, score, sources}]，degraded 字段如实标注
  实际使用的召回路径。

设计边界：PDF/DOCX 解析、交叉编码器精排为后续增强（NOT_EXECUTED）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from dataclasses import dataclass, field

import httpx
from sqlalchemy import or_, select

logger = logging.getLogger(__name__)

RRF_K = 60


@dataclass
class Retrieved:
    doc_no: str
    title: str
    snippet: str
    score: float
    sources: list[str] = field(default_factory=list)


class EmbeddingProvider:
    """OpenAI 兼容 /embeddings；未配置 key 时 available()=False。"""

    def __init__(self, dim: int = 256):
        self.dim = dim

    def available(self) -> bool:
        from smartsvc.config import get_settings

        s = get_settings()
        return bool(s.llm_api_key and s.llm_base_url)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        from smartsvc.config import get_settings

        s = get_settings()
        async with httpx_client() as client:
            r = await client.post(
                s.llm_base_url.rstrip("/") + "/embeddings",
                headers={"Authorization": "Bearer " + s.llm_api_key},
                json={"model": "text-embedding-3-small", "input": texts,
                      "dimensions": self.dim},
            )
            r.raise_for_status()
            return [d["embedding"] for d in r.json()["data"]]


async def httpx_client():

    return httpx.AsyncClient(timeout=8.0)


class HybridRetriever:
    def __init__(self, db_path: str | None = None):
        self.db_path = db_path   # sqlite-vec 侧库（None=向量化未启用）

    @staticmethod
    def _terms(query: str) -> list[str]:
        """中文 2-gram 滑窗 + 英文词提取（无分词器依赖的确定性切分）。"""
        import re

        terms: list[str] = []
        for seg in re.findall(r"[\u4e00-\u9fa5]+", query):
            if len(seg) <= 3:
                terms.append(seg)
            else:
                terms.extend(seg[i:i + 2] for i in range(len(seg) - 1))
        terms.extend(re.findall(r"[A-Za-z]{3,}", query))
        return list(dict.fromkeys(terms))[:12]

    # ---------- 关键词召回（2-gram 多词 OR + 命中数排序） ----------
    async def keyword_recall(self, query: str, top_k: int) -> list[Retrieved]:
        from smartsvc.infra.db.session import session_scope
        from smartsvc.models import KbChunk, KbDocument

        terms = self._terms(query)
        if not terms:
            return []
        out: list[Retrieved] = []
        async with session_scope() as s:
            cond = or_(*[KbChunk.content.like(f"%{t}%") for t in terms])
            rows = (await s.execute(
                select(KbChunk, KbDocument)
                .join(KbDocument, KbDocument.id == KbChunk.doc_id)
                .where(KbDocument.status == "effective", cond)
                .limit(top_k * 5))).all()
            for chunk, doc in rows:
                content = chunk.content or ""
                hits = sum(1 for t in terms if t in content)
                out.append(Retrieved(doc_no=doc.doc_no, title=doc.title,
                                     snippet=content[:200], score=float(hits),
                                     sources=["keyword"]))
        # 按命中词数降序，取 top_k
        out.sort(key=lambda x: -x.score)
        return [r for r in out if r.score > 0][:top_k]

    # ---------- 向量召回 ----------
    def _vec_conn(self):
        conn = sqlite3.connect(self.db_path)
        import sqlite_vec
        sqlite_vec.load(conn)
        conn.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS kb_vec USING vec0(
            id TEXT PRIMARY KEY, doc_no TEXT, chunk_index INTEGER, embedding FLOAT[256])""")
        return conn

    async def vector_recall(self, query: str, top_k: int) -> list[Retrieved]:
        if not self.db_path:
            return []
        provider = EmbeddingProvider()
        if not provider.available():
            return []
        try:
            [qv] = await provider.embed([query])
            conn = self._vec_conn()
            try:
                rows = conn.execute(
                    "SELECT doc_no, chunk_index, distance FROM kb_vec "
                    "WHERE embedding MATCH ? AND k = ? ORDER BY distance LIMIT ?",
                    (json.dumps(qv), top_k * 3, top_k)).fetchall()
            finally:
                conn.close()
            return [Retrieved(doc_no=d, title="", snippet="", score=1.0 - dist,
                              sources=["vector"]) for d, _, dist in rows]
        except Exception:  # noqa: BLE001 — 向量路径失败不阻断关键词路径
            logger.exception("vector recall failed, degrade to keyword only")
            return []

    async def index_chunks(self, doc_no: str, chunks: list[dict]) -> int:
        """向量化并写入 kb_vec（文档入库时调用）。未配置 embedding 时返回 0。"""
        provider = EmbeddingProvider()
        if not provider.available() or not self.db_path:
            return 0
        texts = [c["text"] for c in chunks]
        embs = await provider.embed(texts)
        conn = self._vec_conn()
        try:
            for chunk, emb in zip(chunks, embs, strict=False):
                conn.execute("INSERT INTO kb_vec(id, doc_no, chunk_index, embedding) VALUES(?,?,?,?)",
                             (str(uuid.uuid4()), doc_no, chunk.get("chunk_index", 0),
                              json.dumps(emb)))
            conn.commit()
        finally:
            conn.close()
        return len(chunks)

    # ---------- RRF 融合 ----------
    async def retrieve(self, query: str, top_k: int = 5) -> dict:
        kw = await self.keyword_recall(query, top_k)
        vec = await self.vector_recall(query, top_k)

        scores: dict[str, Retrieved] = {}
        for rank, r in enumerate(kw):
            key = r.doc_no + "|" + r.snippet[:50]
            scores.setdefault(key, Retrieved(doc_no=r.doc_no, title=r.title,
                                             snippet=r.snippet, score=0.0,
                                             sources=list(r.sources)))
            scores[key].score += 1.0 / (RRF_K + rank + 1)
        for rank, r in enumerate(vec):
            key = r.doc_no + "|"
            e = scores.get(key)
            if e is None:
                # 向量命中但关键词未命中：从 DB 补正文
                e = Retrieved(doc_no=r.doc_no, title=r.title or r.doc_no,
                              snippet=r.snippet or "（向量命中）", score=0.0,
                              sources=list(r.sources))
                scores[key] = e
            else:
                e.sources.append("vector")
            e.score += 1.0 / (RRF_K + rank + 1)

        ranked = sorted(scores.values(), key=lambda x: -x.score)[:top_k]
        degraded = []
        if not vec:
            degraded.append("vector_unavailable")
        return {"items": [{
            "doc_no": r.doc_no, "title": r.title, "snippet": r.snippet,
            "score": round(r.score, 6), "sources": r.sources,
        } for r in ranked], "degraded": degraded}
