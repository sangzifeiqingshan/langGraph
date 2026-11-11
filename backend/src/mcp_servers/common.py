"""MCP Server 公共设施：上下文构造、错误映射、统一日志。"""
from __future__ import annotations

import os
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from smartsvc.mcp_client.gateway import ToolContext
from smartsvc.mcp_client.gateway import call as gateway_call
from smartsvc.mcp_client.policy import ToolForbidden, ToolNotFound

# 生产应改为"内部服务凭证 + 审批单校验"；MVP 由 server 侧固定执行身份，
# 因为 MCP Server 只对内部调用方开放（compose 内网、无公网入口）。
SERVER_IDENTITY = {
    "order": os.environ.get("SVC_MCP_ORDER_IDENTITY", "user_session"),
    "aftersales": os.environ.get("SVC_MCP_AFTERSALES_IDENTITY", "system_approved"),
    "kb": os.environ.get("SVC_MCP_KB_IDENTITY", "user_session"),
}


def make_server(name: str, domain: str) -> FastMCP:
    """建 server。HTTP 模式下端口从环境变量读，便于 compose 暴露。"""
    return FastMCP(
        name,
        host=os.environ.get("SVC_MCP_HOST", "0.0.0.0"),
        port=int(os.environ.get("SVC_MCP_PORT", "8000")),
    )


def run_server(server: FastMCP, default_port: int) -> None:
    """默认 stdio（MCP 标准、可被任意客户端 spawn）；容器内可切 streamable-http。"""
    transport = os.environ.get("SVC_MCP_TRANSPORT", "stdio").lower()
    if transport in ("streamable-http", "http"):
        os.environ.setdefault("SVC_MCP_PORT", str(default_port))
        server.settings.port = int(os.environ.get("SVC_MCP_PORT", str(default_port)))
        server.run(transport="streamable-http")
    else:
        server.run(transport="stdio")


async def invoke(domain: str, tool: str, user_id: int, args: dict[str, Any]) -> dict[str, Any]:
    """经 Gateway 调用，并把领域异常映射为 MCP ToolError（不吞错、不返回伪成功）。"""
    ctx = ToolContext(user_id=int(user_id), identity=SERVER_IDENTITY[domain],
                      run_id=f"mcp-{domain}", trace_id=f"mcp-{domain}-{tool}")
    try:
        return await gateway_call(tool, args, ctx)
    except ToolNotFound as exc:
        raise ToolError(f"TOOL_NOT_FOUND: {exc}") from exc
    except ToolForbidden as exc:
        raise ToolError(f"FORBIDDEN: {exc}") from exc
    except PermissionError as exc:
        raise ToolError(f"FORBIDDEN: {exc}") from exc
    except LookupError as exc:
        raise ToolError(f"NOT_FOUND: {exc}") from exc
    except ValueError as exc:
        raise ToolError(f"INVALID_ARGS: {exc}") from exc
