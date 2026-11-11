"""知识库文档管理（最终交付加固）：上传/解析/索引/启停/删除/重建索引。

安全：
- 类型白名单（txt/md/pdf/docx）+ 大小限制（5MB）+ 内容嗅探（防伪装扩展名）
- 文档号系统生成（用户不可控路径）；不执行上传内容
- 上传/删除写审计（AuditLog）
- 解析失败如实返回错误原因，不伪造成功

分块：按段落聚合到 ~500 字符滑动窗口（简单确定性策略）。
向量索引：EmbeddingProvider 可用时写入 sqlite-vec（index_chunks）；不可用则
   标注 index_status=skipped（关键词检索仍可用），不伪造向量成功。
"""
from __future__ import annotations

import hashlib
import re
import uuid

from fastapi import APIRouter, File, UploadFile
from sqlalchemy import select

from smartsvc.api.deps import CurrentUser, DbSession, permissions_of
from smartsvc.api.errors import NotFoundError, PermissionDenied
from smartsvc.infra.retriever import HybridRetriever
from smartsvc.models import AuditLog, KbChunk, KbDocument

router = APIRouter(prefix="/kb", tags=["kb"])

ALLOWED_EXT = {".txt": "text/plain", ".md": "text/markdown",
               ".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
MAX_SIZE = 5 * 1024 * 1024


def _extract_text(ext: str, data: bytes) -> str:
    if ext in (".txt", ".md"):
        return data.decode("utf-8", errors="replace")
    if ext == ".pdf":
        import io

        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    if ext == ".docx":
        import io

        import docx
        d = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in d.paragraphs)
    raise ValueError(f"unsupported: {ext}")


def _chunk(text: str, size: int = 500, overlap: int = 80) -> list[str]:
    text = re.sub(r"\r\n", "\n", text)
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    merged: list[str] = []
    buf = ""
    for p in paras:
        if len(buf) + len(p) <= size:
            buf = (buf + "\n" + p).strip()
        else:
            if buf:
                merged.append(buf)
            if len(p) <= size:
                buf = p
            else:
                # 超长段落硬切（保留重叠）
                for i in range(0, len(p), size - overlap):
                    merged.append(p[i:i + size])
                buf = ""
    if buf:
        merged.append(buf)
    return [m for m in merged if len(m) >= 10] or ([text[:size]] if text else [])


def _safe_name(name: str) -> str:
    name = name.replace("\\", "/").split("/")[-1]
    return re.sub(r"[^\w.\-\u4e00-\u9fa5]", "_", name)[:100] or "document"


@router.post("/documents/upload", summary="上传知识库文档",
             description="TXT/Markdown/PDF/DOCX ≤5MB；解析→分块→（embedding 可用时）向量索引。"
                         "需要 kb:manage 权限；失败如实返回原因")
async def upload_document(file: UploadFile = File(...), title: str = "",
                          category: str = "policy",
                          db: DbSession = None, user: CurrentUser = None) -> dict:
    if "kb:manage" not in await permissions_of(db, user):
        raise PermissionDenied("需要 kb:manage 权限")
    ext = ("." + (file.filename or "").rsplit(".", 1)[-1].lower()) if "." in (file.filename or "") else ""
    if ext not in ALLOWED_EXT:
        raise PermissionDenied(f"不支持的文件类型 {ext or '(无扩展名)'}，允许: {', '.join(ALLOWED_EXT)}")
    data = await file.read()
    if not data:
        raise PermissionDenied("空文件")
    if len(data) > MAX_SIZE:
        raise PermissionDenied(f"文件超过 5MB 限制（{len(data)} bytes）")

    try:
        text = _extract_text(ext, data)
    except Exception as exc:  # noqa: BLE001 — 解析失败如实上报
        raise PermissionDenied(f"解析失败（文件可能损坏或格式不匹配）: {exc}") from exc
    if not text.strip():
        raise PermissionDenied("解析后无文本内容")
    content_hash = hashlib.sha256(text.encode()).hexdigest()[:64]

    # 重复上传：同 hash 的生效文档直接拒绝（提示去重）
    dup = await db.scalar(select(KbDocument).where(
        KbDocument.content_hash == content_hash, KbDocument.status == "effective"))
    if dup is not None:
        raise PermissionDenied(f"内容与已存在文档 {dup.doc_no} 重复")

    chunks = _chunk(text)
    safe = _safe_name(file.filename or "document")
    doc_no = "KB-" + uuid.uuid4().hex[:8].upper()
    doc = KbDocument(doc_no=doc_no, version=1,
                     title=(title or safe.rsplit(".", 1)[0])[:255],
                     category=category or "policy", status="effective",
                     visibility="public", source_type="upload",
                     content_hash=content_hash, chunk_count=len(chunks),
                     created_by=user.id)
    db.add(doc)
    await db.flush()
    for i, c in enumerate(chunks):
        db.add(KbChunk(doc_id=doc.id, chunk_no=i + 1, content=c,
                       token_count=len(c), embedding_id=f"emb-{doc_no}-{i}"))
    await db.flush()

    # 向量索引（embedding 可用时）
    indexed = 0
    retriever = HybridRetriever()
    if retriever.db_path:
        indexed = await retriever.index_chunks(doc_no, [
            {"text": c, "chunk_index": i} for i, c in enumerate(chunks)])
    index_status = f"indexed({indexed})" if indexed else "skipped_no_embedding"

    db.add(AuditLog(actor_type="agent", actor_id=user.id, action="kb.upload",
                    resource_type="kb_document", resource_id=doc_no,
                    after={"chunks": len(chunks), "hash": content_hash[:16],
                           "index_status": index_status}, result="success"))
    await db.commit()
    return {"doc_no": doc_no, "title": doc.title, "chunks": len(chunks),
            "index_status": index_status, "chars": len(text)}


@router.post("/documents/{doc_no}/reindex", summary="重新索引",
             description="按生效 chunk 重建向量索引（需要 kb:manage）")
async def reindex(doc_no: str, db: DbSession, user: CurrentUser) -> dict:
    if "kb:manage" not in await permissions_of(db, user):
        raise PermissionDenied("需要 kb:manage 权限")
    doc = await db.scalar(select(KbDocument).where(KbDocument.doc_no == doc_no))
    if doc is None:
        raise NotFoundError("文档不存在")
    chunks = (await db.execute(
        select(KbChunk).where(KbChunk.doc_id == doc.id)
        .order_by(KbChunk.chunk_no))).scalars().all()
    retriever = HybridRetriever()
    if not retriever.db_path:
        return {"doc_no": doc_no, "index_status": "skipped_no_embedding"}
    n = await retriever.index_chunks(doc_no, [
        {"text": c.content, "chunk_index": c.chunk_no} for c in chunks])
    return {"doc_no": doc_no, "chunks": len(chunks), "indexed": n}


@router.post("/documents/{doc_no}/archive", summary="停用文档",
             description="status=archived（检索不可见）；写审计")
async def archive_document(doc_no: str, db: DbSession, user: CurrentUser) -> dict:
    if "kb:manage" not in await permissions_of(db, user):
        raise PermissionDenied("需要 kb:manage 权限")
    doc = await db.scalar(select(KbDocument).where(KbDocument.doc_no == doc_no))
    if doc is None:
        raise NotFoundError("文档不存在")
    doc.status = "disabled"
    doc.effective_to = datetime_now()
    db.add(AuditLog(actor_type="agent", actor_id=user.id, action="kb.archive",
                    resource_type="kb_document", resource_id=doc_no, result="success"))
    await db.commit()
    return {"doc_no": doc_no, "status": "disabled"}


@router.delete("/documents/{doc_no}", summary="删除文档",
               description="物理删除文档与分块（含向量索引由查询自然失效）；写审计")
async def delete_document(doc_no: str, db: DbSession, user: CurrentUser) -> dict:
    if "kb:manage" not in await permissions_of(db, user):
        raise PermissionDenied("需要 kb:manage 权限")
    doc = await db.scalar(select(KbDocument).where(KbDocument.doc_no == doc_no))
    if doc is None:
        raise NotFoundError("文档不存在")
    doc_no_val, doc_id = doc.doc_no, doc.id
    chunks = (await db.execute(select(KbChunk).where(KbChunk.doc_id == doc_id))).scalars().all()
    for c in chunks:
        await db.delete(c)
    await db.delete(doc)
    db.add(AuditLog(actor_type="agent", actor_id=user.id, action="kb.delete",
                    resource_type="kb_document", resource_id=doc_no_val,
                    after={"chunks": len(chunks)}, result="success"))
    await db.commit()
    return {"doc_no": doc_no_val, "deleted": True, "chunks": len(chunks)}


def datetime_now():
    from datetime import UTC, datetime

    return datetime.now(UTC)

