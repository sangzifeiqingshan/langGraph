"""order-mcp：4 个只读工具（02 §7.4）。"""
from __future__ import annotations

from typing import Any

from mcp_servers.common import invoke, make_server, run_server

server = make_server("order-mcp", "order")


@server.tool(name="order.get_order", description="按订单号查订单详情（含明细与版本），只读")
async def get_order(order_no: str, user_id: int) -> dict[str, Any]:
    return await invoke("order", "order.get_order", user_id, {"order_no": order_no})


@server.tool(name="order.list_orders", description="按用户列出最近订单，只读")
async def list_orders(user_id: int, limit: int = 10) -> dict[str, Any]:
    return await invoke("order", "order.list_orders", user_id, {"limit": limit})


@server.tool(name="order.get_payment", description="查订单支付流水，只读")
async def get_payment(order_no: str, user_id: int) -> dict[str, Any]:
    return await invoke("order", "order.get_payment", user_id, {"order_no": order_no})


@server.tool(name="order.get_shipment", description="查订单物流节点，只读")
async def get_shipment(order_no: str, user_id: int) -> dict[str, Any]:
    return await invoke("order", "order.get_shipment", user_id, {"order_no": order_no})


def main() -> None:
    run_server(server, 8001)


if __name__ == "__main__":
    main()
