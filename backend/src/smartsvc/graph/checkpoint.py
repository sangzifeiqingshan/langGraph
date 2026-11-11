"""Checkpointer 工厂（03 §14）。

- `SVC_CHECKPOINT_DSN` 为空 → 进程内 InMemorySaver（dev/test 默认）
- `sqlite:///path`        → AsyncSqliteSaver（跨进程可恢复，用于验证"杀进程后 resume"）
- `postgresql://...`      → 需安装 langgraph-checkpoint-postgres；未安装时降级并记录
"""
from __future__ import annotations

import logging
import pathlib
from typing import Any

import aiosqlite
from langgraph.checkpoint.memory import InMemorySaver

from smartsvc.config import get_settings

logger = logging.getLogger(__name__)

_saver: Any = None
_pg_cm: Any = None
_conn: aiosqlite.Connection | None = None
_mode: str = "uninitialised"


async def get_checkpointer() -> Any:
    global _saver, _pg_cm, _conn, _mode
    if _saver is not None:
        return _saver
    dsn = (get_settings().checkpoint_dsn or "").strip()
    if not dsn:
        _saver, _mode = InMemorySaver(), "memory"
        return _saver
    if dsn.startswith("sqlite"):
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        raw = dsn.split("///")[-1]
        p = pathlib.Path(raw)
        p.parent.mkdir(parents=True, exist_ok=True)
        _conn = await aiosqlite.connect(p)
        _saver = AsyncSqliteSaver(_conn)
        await _saver.setup()
        _mode = "sqlite"
        return _saver
    if dsn.startswith("postgres"):
        try:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        except ImportError:
            _saver, _mode = InMemorySaver(), "memory_fallback_postgres"
            return _saver
        # from_conn_string 返回 async context manager，必须 __aenter__ 才是 saver 实例
        global _pg_cm
        _pg_cm = AsyncPostgresSaver.from_conn_string(dsn)
        _saver = await _pg_cm.__aenter__()
        await _saver.setup()
        _mode = "postgres"
        return _saver
    _saver, _mode = InMemorySaver(), "memory"
    return _saver


def checkpointer_mode() -> str:
    return _mode


async def reset_checkpointer() -> None:
    """测试用：释放并重建。"""
    global _saver, _pg_cm, _conn, _mode
    if _pg_cm is not None:
        try:
            await _pg_cm.__aexit__(None, None, None)
        except Exception:  # noqa: BLE001
            logger.warning("pg checkpointer exit failed", exc_info=True)
        _pg_cm = None
    if _conn is not None:
        await _conn.close()
    _saver, _conn, _mode = None, None, "uninitialised"
