"""节点包装：统一步数计数、异常收敛、写契约记录（03 §7.2）。"""
from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from smartsvc.graph.state import ServiceState

logger = logging.getLogger(__name__)

NodeFn = Callable[[ServiceState], Awaitable[dict[str, Any]]]


def counted(name: str, fn: NodeFn) -> NodeFn:
    @functools.wraps(fn)
    async def _inner(state: ServiceState) -> dict[str, Any]:
        try:
            out = await fn(state)
        except Exception as exc:  # noqa: BLE001
            logger.exception("node %s failed", name)   # 保留堆栈，便于回放定位
            return {"step_count": int(state.get("step_count", 0)) + 1,
                    "errors": [{"code": "NODE_ERROR", "node": name,
                                "detail": f"{type(exc).__name__}: {exc}"}]}
        out = dict(out or {})
        out["step_count"] = int(state.get("step_count", 0)) + 1
        return out

    _inner.__node_name__ = name  # type: ignore[attr-defined]
    return _inner
