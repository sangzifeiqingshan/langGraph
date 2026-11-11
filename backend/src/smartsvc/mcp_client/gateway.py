"""Tool Gateway：五道关（权限 / 参数 / 幂等提示 / 超时重试 / 审计）。

节点不得直连服务，一律经此入口；每次调用落 `tool_calls`（03 §18、FR-OBS-002）。
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from smartsvc.infra import metrics
from smartsvc.infra.db.session import session_scope
from smartsvc.mcp_client.policy import (
    ToolForbidden,
    ToolNotFound,
    check_identity,
    get_policy,
)
from smartsvc.models import ToolCall

logger = logging.getLogger(__name__)

Handler = Callable[["ToolContext", dict[str, Any]], Awaitable[dict[str, Any]]]
_HANDLERS: dict[str, Handler] = {}


@dataclass
class ToolContext:
    user_id: int
    identity: str = "user_session"
    run_id: str = ""
    trace_id: str = ""
    session_factory: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


class ToolTimeout(Exception):
    pass


class ToolNotSent(Exception):
    """请求未发出（可安全重试一次）。"""


class ToolResultUnknown(Exception):
    """请求已发出、响应丢失：结果未知，禁止重试。"""


class ToolRejected(Exception):
    """服务端明确失败。"""


def register(name: str) -> Callable[[Handler], Handler]:
    def _deco(fn: Handler) -> Handler:
        _HANDLERS[name] = fn
        return fn
    return _deco


def registered() -> list[str]:
    return sorted(_HANDLERS)


async def call(name: str, args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    policy = get_policy(name)          # ① 已注册？
    check_identity(policy, ctx.identity)   # ② 执行身份
    handler = _HANDLERS.get(name)
    if handler is None:
        raise ToolNotFound(name)

    attempt, started = 0, time.perf_counter()
    status, error_code, result = "ok", None, None
    try:
        while True:
            attempt += 1
            try:
                result = await asyncio.wait_for(handler(ctx, args), timeout=policy.timeout_s)
                break
            except TimeoutError:
                raise ToolResultUnknown(f"{name} timeout") from None
            except ToolNotSent:
                if attempt <= policy.retry:
                    continue
                raise
    except ToolNotSent as exc:
        status, error_code = "error", "NOT_SENT"
        raise ToolTimeout(str(exc)) from exc
    except ToolResultUnknown:
        status, error_code = "conflict", "RESULT_UNKNOWN"
        raise
    except ToolForbidden:
        status, error_code = "error", "FORBIDDEN"
        raise
    except Exception as exc:  # noqa: BLE001
        status, error_code = "error", type(exc).__name__
        raise
    finally:
        elapsed = time.perf_counter() - started
        metrics.observe("smartsvc_tool_latency_seconds", elapsed, tool=name)
        metrics.inc("smartsvc_tool_calls_total", status=status, tool=name)
        await _audit(ctx, name, args, status, error_code,
                     int(elapsed * 1000))
    return result or {}


async def _audit(ctx: ToolContext, name: str, args: dict, status: str,
                 error_code: str | None, latency_ms: int) -> None:
    masked = {k: ("***" if k in ("phone", "id_card", "password") else v)
              for k, v in (args or {}).items()}
    try:
        async with session_scope() as s:
            s.add(ToolCall(
                run_id=ctx.run_id or "unknown", trace_id=ctx.trace_id or uuid.uuid4().hex,
                tool_name=name, args_masked=masked, status=status,
                latency_ms=latency_ms, error_code=error_code,
            ))
    except Exception:  # noqa: BLE001
        # 审计失败不得影响主流程，但必须留下痕迹（FR-OBS-004 审计不可丢失）
        logger.warning("tool audit write failed", exc_info=True,
                       extra={"tool": name, "run_id": ctx.run_id})
