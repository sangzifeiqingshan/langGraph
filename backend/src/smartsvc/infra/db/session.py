"""数据库会话与租户级锁。

- 生产：PostgreSQL（asyncpg）；测试：SQLite（aiosqlite）；
- 线程锁：会话级 advisory lock，必须由**同一条专用连接**持有整个 run（05 §13.4）。
  SQLite 无 advisory lock，退化为进程内 asyncio.Lock（仅测试用）。
"""
from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from smartsvc.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None

_local_locks: dict[str, asyncio.Lock] = {}


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        s = get_settings()
        kwargs: dict = {"echo": False, "future": True}
        if s.is_sqlite:
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in s.database_dsn:
                from sqlalchemy.pool import StaticPool

                kwargs["poolclass"] = StaticPool
        else:
            kwargs.update(pool_size=s.db_pool_size, max_overflow=s.db_max_overflow,
                      pool_pre_ping=True)
        # asyncpg 专属参数必须走 connect_args（D-22：放进 engine kwargs 会直接 TypeError）
        if "postgresql" in s.database_dsn:
            kwargs["connect_args"] = {"command_timeout": 30, "statement_cache_size": 0}
        _engine = create_async_engine(s.database_dsn, **kwargs)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


async def reset_engine() -> None:
    """测试用：释放并丢弃当前引擎（切换库或清理内存库）。"""
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    if _sessionmaker is None:
        get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as s:
        try:
            yield s
            await s.commit()
        except Exception:
            await s.rollback()
            raise


async def init_schema() -> None:
    """仅用于 dev/test：建表。生产必须走 Alembic。"""
    from smartsvc.models import Base

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def lock_key(thread_id: str) -> int:
    h = hashlib.sha256(thread_id.encode()).hexdigest()[:15]
    return int(h, 16)


@asynccontextmanager
async def thread_lock(thread_id: str) -> AsyncIterator[None]:
    """同一 thread 串行化（03 §20.8）。

    PostgreSQL 用会话级 advisory lock，并由**专用连接**持有；
    其他方言退化为进程内锁，仅测试可用。
    """
    settings = get_settings()
    key = lock_key(thread_id)

    if settings.is_sqlite:
        # 语义与 PG 分支一致：同 thread 并发的第二个请求**立即拒绝**（03 §20.8，
        # HTTP 409 SESSION_BUSY），而不是排队等待。
        # 注：asyncio 单线程中 locked() 检查与 raise 之间无 await 点，天然原子；
        # 第二轮 D-24 修复引入的 wait_for 等待语义与 PG 的 try_lock 语义不一致
        # （SQLite 串行 / PG 立即拒绝），本轮统一为"立即拒绝"。
        lock = _local_locks.setdefault(thread_id, asyncio.Lock())
        if lock.locked():
            raise ThreadBusy(thread_id)
        try:
            async with lock:
                yield
        finally:
            # 无等待者时回收，防止 _local_locks 无限增长
            if not lock.locked() and lock._waiters is not None and not lock._waiters:
                _local_locks.pop(thread_id, None)
        return

    engine = get_engine()
    async with engine.connect() as conn:          # 专用连接，贯穿整个 run
        got = await conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})
        if not got:
            raise ThreadBusy(thread_id)
        try:
            yield
        finally:
            await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
            await conn.commit()


class ThreadBusy(Exception):
    """同一会话已有执行流（HTTP 409 SESSION_BUSY）。"""

    def __init__(self, thread_id: str):
        super().__init__(f"thread {thread_id} is busy")
        self.thread_id = thread_id
