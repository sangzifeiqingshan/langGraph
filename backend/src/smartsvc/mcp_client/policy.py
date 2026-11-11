"""工具策略表（02 §7.4 + 03 §13.3 的落地）。

原则：重试次数由「副作用 × 失败位置 × 是否同值幂等」共同决定，
不按"读/写"二分，也不允许节点自行重试。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolPolicy:
    name: str
    side_effect: bool = False
    idempotent_by_value: bool = False   # 同参数重复调用安全
    timeout_s: float = 3.0
    retry: int = 1                       # 仅对「请求未发出」生效；响应丢失一律不重试
    min_identity: str = "user_session"   # 最低执行身份

    @property
    def is_write(self) -> bool:
        return self.side_effect


TOOLS: dict[str, ToolPolicy] = {
    # ---- 订单 MCP（4 个只读）----
    "order.get_order":      ToolPolicy("order.get_order", timeout_s=3, retry=1),
    "order.list_orders":    ToolPolicy("order.list_orders", timeout_s=3, retry=1),
    "order.get_payment":    ToolPolicy("order.get_payment", timeout_s=3, retry=1),
    "order.get_shipment":   ToolPolicy("order.get_shipment", timeout_s=5, retry=2),
    # ---- 售后 MCP（1 读 4 写）----
    "aftersales.get_status": ToolPolicy("aftersales.get_status", timeout_s=3, retry=1),
    "aftersales.create_request": ToolPolicy(
        "aftersales.create_request", side_effect=True, idempotent_by_value=True,
        timeout_s=8, retry=0),
    "aftersales.request_intercept": ToolPolicy(
        "aftersales.request_intercept", side_effect=True, idempotent_by_value=True,
        timeout_s=8, retry=0, min_identity="system_approved"),
    "aftersales.execute_refund": ToolPolicy(
        "aftersales.execute_refund", side_effect=True, idempotent_by_value=False,
        timeout_s=15, retry=0, min_identity="system_approved"),
    "aftersales.sync_ticket": ToolPolicy(
        "aftersales.sync_ticket", side_effect=True, idempotent_by_value=True,
        timeout_s=8, retry=0),
    # ---- 知识库 MCP（2 个只读）----
    "kb.search":            ToolPolicy("kb.search", timeout_s=4, retry=1),
    "kb.get_document":      ToolPolicy("kb.get_document", timeout_s=3, retry=1),
}

IDENTITY_RANK = {"user_session": 0, "agent_session": 0, "system_approved": 1}


class ToolNotFound(Exception):
    pass


class ToolForbidden(Exception):
    pass


def get_policy(name: str) -> ToolPolicy:
    p = TOOLS.get(name)
    if p is None:
        raise ToolNotFound(name)
    return p


def check_identity(policy: ToolPolicy, identity: str) -> None:
    if IDENTITY_RANK.get(identity, -1) < IDENTITY_RANK.get(policy.min_identity, 99):
        raise ToolForbidden(
            f"{policy.name} 需要执行身份 {policy.min_identity}，当前 {identity}")


def assert_policies_consistent() -> None:
    """红线：有副作用且配置了重试的工具，必须同值幂等。"""
    bad = [p.name for p in TOOLS.values()
           if p.side_effect and p.retry > 0 and not p.idempotent_by_value]
    assert not bad, f"违反重试红线: {bad}"
    assert len(TOOLS) == 11, f"工具数量应为 11，实际 {len(TOOLS)}"
