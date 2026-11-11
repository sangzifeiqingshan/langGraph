"""知识库接口（MVP：关键词检索，无向量/重排）。"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from smartsvc.api.deps import CurrentUser
from smartsvc.mcp_client.gateway import ToolContext
from smartsvc.mcp_client.gateway import call as tool_call

router = APIRouter(prefix="/kb", tags=["kb"])


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    top_k: int = Field(default=5, ge=1, le=20)


@router.post("/search", summary="知识库检索",
             description="关键词检索生效中的文档（MVP 无向量/重排，无命中返回空并标注 degraded）")
async def search(payload: SearchIn, user: CurrentUser) -> dict:
    ctx = ToolContext(user_id=user.id, identity="user_session")
    return await tool_call("kb.search", {"query": payload.query, "top_k": payload.top_k}, ctx)


@router.get("/documents/{doc_no}", summary="文档全文",
             description="按文档号取生效版本的全文（分块拼接）")
async def document(doc_no: str, user: CurrentUser) -> dict:
    ctx = ToolContext(user_id=user.id, identity="user_session")
    return await tool_call("kb.get_document", {"doc_no": doc_no}, ctx)
