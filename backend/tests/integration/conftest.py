"""集成测试夹具：真实 FastAPI + 真实 SQLite + 真实服务层。"""
from __future__ import annotations

import os

# 必须在导入 smartsvc 之前设置环境
os.environ.setdefault("SVC_ENV", "test")
os.environ.setdefault("SVC_DATABASE_DSN", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("SVC_MOCK_GATEWAY_LATENCY_MS", "0")

import pytest_asyncio  # noqa: E402

from tests.conftest import login  # noqa: E402


@pytest_asyncio.fixture()
async def finance_token(client):
    return await login(client, "13800000003")
