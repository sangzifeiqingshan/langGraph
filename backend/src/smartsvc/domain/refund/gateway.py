"""支付网关适配层（MVP 为 Mock，真实对接只替换本文件）。

失败语义严格对应 03 §13.3：
- ConnectFailed：请求未发出 → 可安全重试
- ReadTimeout   ：请求已发出、响应丢失 → 结果未知，禁止重试
- Rejected      ：服务端明确失败 → 终态 failed
"""
from __future__ import annotations

import asyncio
import random
import uuid
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select

from smartsvc.config import get_settings
from smartsvc.constants import REFUND_SUCCESS
from smartsvc.infra.db.session import session_scope


class GatewayOutcome(StrEnum):
    SUCCESS = "success"
    UNKNOWN = "unknown"        # 超时/响应丢失
    FAILED = "failed"          # 明确失败
    NOT_SENT = "not_sent"      # 连接未建立


@dataclass
class RefundResult:
    outcome: GatewayOutcome
    gateway_refund_no: str | None = None
    error_code: str | None = None
    message: str = ""


class ConnectFailed(Exception):
    """请求未发出（可安全重试一次）。"""


class ReadTimeout(Exception):
    """请求已发出、响应丢失（结果未知）。"""


class Rejected(Exception):
    """网关明确拒绝。"""


class MockPaymentGateway:
    """可注入故障的 Mock 网关，用于覆盖 03 §13.3 的全部失败分支。

    D-29：对账（query_refund）以**数据库**为准（D-32 修复）——
    进程内字典在多 worker 部署下失效（A worker 写入，B worker 查不到，
    会把 unknown 误判为 failed → 重复退款风险）。
    查库逻辑：RefundTransaction 按 idem_key 找 gateway_refund_no 非空的 success 记录。
    """

    def __init__(self, mode: str = "success", latency_ms: int | None = None):
        s = get_settings()
        self.mode = mode
        self.latency_ms = s.mock_gateway_latency_ms if latency_ms is None else latency_ms

    async def refund(self, *, payment_no: str, amount: Decimal, idem_key: str) -> RefundResult:
        if self.latency_ms:
            await asyncio.sleep(self.latency_ms / 1000)

        if self.mode == "not_sent":
            raise ConnectFailed("connection refused")
        if self.mode == "timeout":
            raise ReadTimeout("read timeout after request sent")
        if self.mode == "rejected":
            raise Rejected("balance insufficient")
        if self.mode == "random":
            r = random.random()
            if r < 0.2:
                raise ReadTimeout("flaky")
            if r < 0.4:
                raise Rejected("flaky reject")
        refund_no = f"GW{uuid.uuid4().hex[:16]}"
        return RefundResult(GatewayOutcome.SUCCESS, gateway_refund_no=refund_no,
                            message="ok")

    async def query_refund(self, *, idem_key: str) -> RefundResult:
        """对账查询：unknown 状态收敛为 success/failed（03 §13.4）。

        D-32：以数据库为准（跨 worker/跨进程），不依赖进程内状态——
        RefundTransaction 回写时已把 gateway_refund_no + status=success 落库，
        按 idem_key 查询即可判定该笔退款在"网关侧"是否成功。
        真实网关对接时替换本方法为对网关查询接口的调用。
        """
        from smartsvc.models import RefundTransaction  # 延迟导入，避免循环依赖

        async with session_scope() as sess:
            rt = await sess.scalar(select(RefundTransaction).where(
                RefundTransaction.idem_key == idem_key,
                RefundTransaction.status == REFUND_SUCCESS,
                RefundTransaction.gateway_refund_no.is_not(None),
            ))
        if rt is not None:
            return RefundResult(GatewayOutcome.SUCCESS,
                                gateway_refund_no=rt.gateway_refund_no,
                                message="found")
        return RefundResult(GatewayOutcome.FAILED, message="not found in gateway")


_gateway: MockPaymentGateway | None = None


def get_gateway() -> MockPaymentGateway:
    global _gateway
    if _gateway is None:
        _gateway = MockPaymentGateway()
    return _gateway


def set_gateway(g: MockPaymentGateway | None) -> None:
    """测试注入。"""
    global _gateway
    _gateway = g
