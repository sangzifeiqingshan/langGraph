"""全局测试夹具：内存库隔离 + 种子（unit / integration / concurrency 共用）。"""
from __future__ import annotations

import os

os.environ.setdefault("SVC_ENV", "test")
# 目标库选择：
#   SVC_TEST_DSN 非空 → 用它（典型是 PostgreSQL，验证行锁/部分索引的真实语义）
#   否则 → 文件型 SQLite（不用 :memory:+StaticPool，否则并发用例会因共享连接互相干扰）
import tempfile  # noqa: E402
from pathlib import Path as _P  # noqa: E402

_TEST_DSN = os.environ.get("SVC_TEST_DSN", "").strip()
_DB_FILE: _P | None = None
if _TEST_DSN:
    os.environ["SVC_DATABASE_DSN"] = _TEST_DSN
else:
    _DB_DIR = _P(tempfile.mkdtemp(prefix="smartsvc-test-"))
    _DB_FILE = _DB_DIR / "t.db"
    os.environ.setdefault("SVC_DATABASE_DSN", f"sqlite+aiosqlite:///{_DB_FILE.as_posix()}")

_IS_PG = os.environ["SVC_DATABASE_DSN"].startswith("postgresql")
os.environ.setdefault("SVC_MOCK_GATEWAY_LATENCY_MS", "0")

import pytest_asyncio  # noqa: E402

from smartsvc.config import get_settings  # noqa: E402
from smartsvc.infra.db.session import init_schema, reset_engine, session_scope  # noqa: E402
from smartsvc.infra.seed import seed  # noqa: E402


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def _prepare_db():
    get_settings.cache_clear()
    await reset_engine()
    if _IS_PG:
        # PG 上按 schema 全量重建（drop_all/create_all），保证用例隔离
        from smartsvc.infra.db.session import get_engine
        from smartsvc.models import Base

        async with get_engine().begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
    else:
        assert _DB_FILE is not None
        _DB_FILE.unlink(missing_ok=True)  # 每个用例一套干净库
        await init_schema()
    async with session_scope() as s:
        await seed(s)
    yield
    # 图与 Checkpointer 是进程级单例，用例之间必须重置，避免 thread 串台
    from smartsvc.graph.builder import reset_graph
    from smartsvc.graph.checkpoint import reset_checkpointer

    await reset_graph()
    await reset_checkpointer()

# ---- HTTP 客户端与登录辅助（api / integration 共用）----
from httpx import ASGITransport, AsyncClient  # noqa: E402


@pytest_asyncio.fixture()
async def client():
    from smartsvc.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def login(client, phone: str) -> str:
    from smartsvc.infra.seed import DEMO_PASSWORD  # noqa: PLC0415

    r = await client.post("/api/v1/auth/login",
                          json={"phone": phone, "password": DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture()
async def customer_token(client):
    return await login(client, "13800000001")


@pytest_asyncio.fixture()
async def supervisor_token(client):
    return await login(client, "13800000002")


@pytest_asyncio.fixture()
async def admin_token(client):
    return await login(client, "13800000004")
