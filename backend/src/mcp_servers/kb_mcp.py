"""kb-mcp：2 个只读工具（关键词检索 / 取文档全文）。"""
from __future__ import annotations

from typing import Any

from mcp_servers.common import invoke, make_server, run_server

server = make_server("kb-mcp", "kb")


@server.tool(name="kb.search",
             description="检索生效中的知识库文档；当前为关键词匹配，无向量/重排（如实返回）")
async def search(query: str, user_id: int, top_k: int = 5) -> dict[str, Any]:
    return await invoke("kb", "kb.search", user_id, {"query": query, "top_k": top_k})


@server.tool(name="kb.get_document", description="按文档号取全文，只读")
async def get_document(doc_no: str, user_id: int) -> dict[str, Any]:
    return await invoke("kb", "kb.get_document", user_id, {"doc_no": doc_no})


def main() -> None:
    run_server(server, 8003)


if __name__ == "__main__":
    main()
