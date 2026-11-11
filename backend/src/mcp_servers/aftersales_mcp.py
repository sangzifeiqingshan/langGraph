"""aftersales-mcp：1 读 4 写（创建/拦截/退款/同步工单）。

写工具均要求幂等键语义由服务层保证；本 server 不重试、不吞错。
"""
from __future__ import annotations

from typing import Any

from mcp_servers.common import invoke, make_server, run_server

server = make_server("aftersales-mcp", "aftersales")


@server.tool(name="aftersales.get_status", description="查售后单状态与工单状态，只读")
async def get_status(request_no: str, user_id: int) -> dict[str, Any]:
    return await invoke("aftersales", "aftersales.get_status", user_id,
                        {"request_no": request_no})


@server.tool(name="aftersales.create_request",
             description="【有副作用】创建售后单；幂等键由服务层按 conv+order+type+scope 生成")
async def create_request(user_id: int, order_no: str, type: str = "refund_only",
                         reason_code: str = "no_reason", scope: str = "item",
                         quantity: int = 1, order_item_id: int | None = None,
                         responsibility: str = "buyer",
                         is_quality_issue: bool = False) -> dict[str, Any]:
    return await invoke("aftersales", "aftersales.create_request", user_id, {
        "order_no": order_no, "type": type, "reason_code": reason_code, "scope": scope,
        "quantity": quantity, "order_item_id": order_item_id,
        "responsibility": responsibility, "is_quality_issue": is_quality_issue,
    })


@server.tool(name="aftersales.request_intercept",
             description="【有副作用】在途订单物流拦截；MVP 转人工，返回 pending")
async def request_intercept(request_no: str, user_id: int) -> dict[str, Any]:
    return await invoke("aftersales", "aftersales.request_intercept", user_id,
                        {"request_no": request_no})


@server.tool(name="aftersales.execute_refund",
             description="【有副作用·需审批】执行退款；需 request_id/amount，禁止重试")
async def execute_refund(request_id: int, amount: str, user_id: int,
                         approval_id: int | None = None) -> dict[str, Any]:
    return await invoke("aftersales", "aftersales.execute_refund", user_id,
                        {"request_id": request_id, "amount": amount,
                         "approval_id": approval_id})


@server.tool(name="aftersales.sync_ticket", description="【有副作用】推进工单状态")
async def sync_ticket(request_no: str, status: str, user_id: int,
                      remark: str = "") -> dict[str, Any]:
    return await invoke("aftersales", "aftersales.sync_ticket", user_id,
                        {"request_no": request_no, "status": status, "remark": remark})


def main() -> None:
    run_server(server, 8002)


if __name__ == "__main__":
    main()
