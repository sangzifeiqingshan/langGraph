"""Checkpointer 工厂（03 §14，优化轮改造）。

- `SVC_CHECKPOINT_DSN` 为空      → 进程内 InMemorySaver（仅 dev/test 允许）
- `sqlite:///path`              → AsyncSqliteSaver（跨进程可恢复）
- `postgresql://...`            → AsyncPostgresSaver（生产推荐，跨进程/多 worker 持久化）

可靠性原则：
- **生产环境禁止静默降级为 MemorySaver**——checkpoint 初始化失败时若 env=prod 直接抛错；
  非 prod 记录 ERROR 并降级 memory（本地开发可继续）。
- **Windows 本地**：psycopg async 需要 SelectorEventLoop，此处统一设置（Linux 容器默认即 selector，无影响）。
- 依赖组合：langgraph-checkpoint 4.3.1 + postgres saver 3.2.0 + sqlite saver 3.1.3（互斥已解除）。
"""
from __future__ import annotations

import asyncio
import logging
import pathlib
import sys
from typing import Any

import aiosqlite
from langgraph.checkpoint.memory import InMemorySaver

from smartsvc.config import get_settings

logger = logging.getLogger(__name__)

_saver: Any = None
_pg_cm: Any = None
_conn: aiosqlite.Connection | None = None
_mode: str = "uninitialised"


def _ensure_psycopg_loop_compatible() -> None:
    """Windows ProactorEventLoop 与 psycopg async 不兼容，切换到 Selector（幂等）。"""
    if sys.platform == "win32" and isinstance(
            asyncio.get_running_loop(), asyncio.ProactorEventLoop):
        logger.warning("Windows ProactorEventLoop 与 psycopg async 不兼容, "
                       "尝试切换为 SelectorEventLoop（新连接生效）")
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


async def get_checkpointer() -> Any:
    global _saver, _pg_cm, _conn, _mode
    if _saver is not None:
        return _saver
    s = get_settings()
    dsn = (s.checkpoint_dsn or "").strip()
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
        except ImportError as exc:
            # 依赖缺失：生产硬失败，非 prod 降级并留痕
            if s.env == "prod":
                raise RuntimeError(
                    "生产环境要求 langgraph-checkpoint-postgres>=3.0（PG Checkpointer）,"
                    "未安装则禁止启动。请: pip install '.[pg]'") from exc
            logger.error("PG Checkpointer 依赖缺失(%s), 降级为 memory（非生产环境）", exc)
            _saver, _mode = InMemorySaver(), "memory_fallback_postgres"
            return _saver
        _ensure_psycopg_loop_compatible()
        try:
            _pg_cm = AsyncPostgresSaver.from_conn_string(dsn)
            _saver = await _pg_cm.__aenter__()
            await _saver.setup()
        except Exception as exc:
            # 连接失败：生产硬失败（避免无声丢失工作流持久化）；非 prod 降级留痕
            if s.env == "prod":
                raise RuntimeError(
                    f"PG Checkpointer 连接/初始化失败, 生产环境禁止降级为 MemorySaver: {exc}") from exc
            logger.error("PG Checkpointer 初始化失败(%s), 降级为 memory（非生产环境）", exc)
            _pg_cm = None
            _saver, _mode = InMemorySaver(), "memory_fallback_postgres"
            return _saver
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
