"""FastAPI 应用入口。"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

# 必须在事件循环创建之前设置：Windows 的默认 ProactorEventLoop 与 psycopg
# async（PG Checkpointer）不兼容，切到 Selector（Linux 容器不受影响）
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from smartsvc.api.errors import install_handlers
from smartsvc.api.v1.router import api_router
from smartsvc.config import get_settings
from smartsvc.infra.db.session import init_schema
from smartsvc.infra.logging import setup_logging, trace_id_var


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    s = get_settings()
    if s.env in ("dev", "test"):
        await init_schema()
        if s.env == "dev" or s.seed_demo:
            # 本地开发自动灌入演示数据（幂等），方便直接跑通流程
            from smartsvc.infra.db.session import session_scope
            from smartsvc.infra.seed import seed

            async with session_scope() as sess:
                await seed(sess)
    # 后台任务：退款对账 + 幂等清理（SVC_BG_TASKS=0 禁用，测试环境避免干扰）
    from smartsvc.infra.tasks import start_background_tasks, stop_background_tasks

    bg = await start_background_tasks()
    try:
        yield
    finally:
        await stop_background_tasks(bg)


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title=s.app_name, version="1.1.0", lifespan=lifespan,
                  description="企业级智能客服与售后工单处理系统（设计基线 merge-20261110）")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173",
                       "http://localhost:8080", "http://127.0.0.1:8080",
                       "http://localhost:8180", "http://127.0.0.1:8180",
                       "http://localhost:8100", "http://127.0.0.1:8100",
                       "http://localhost:18080", "http://127.0.0.1:18080"],  # 本地静态页 + compose nginx
        allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
    )

    @app.middleware("http")
    async def trace_mw(request: Request, call_next):  # noqa: ANN001, ANN202
        request.state.trace_id = request.headers.get("X-Trace-Id") or uuid.uuid4().hex
        token = trace_id_var.set(request.state.trace_id)   # P1-4：业务日志自动带上
        try:
            response = await call_next(request)
        finally:
            trace_id_var.reset(token)
        response.headers["X-Trace-Id"] = request.state.trace_id
        return response

    install_handlers(app)
    app.include_router(api_router, prefix=s.api_prefix)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict:
        return {"status": "ok", "version": "1.1.0", "baseline": "merge-20261110"}

    @app.get("/readyz", tags=["ops"])
    async def readyz() -> dict:
        from sqlalchemy import text

        from smartsvc.config import get_settings as _gs
        from smartsvc.infra.db.session import get_engine

        checks: dict[str, str] = {"database": "ok"}
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))

        # MCP：streamable-http 模式下真实探测三个 Server；stdio 未部署 → disabled
        if os.environ.get("SVC_MCP_TRANSPORT", "stdio").lower() in ("streamable-http", "http"):
            # P1-6：async 探测（禁止在事件循环里用阻塞 urllib）
            async def _ping(name: str, port: int) -> str:
                import httpx

                try:
                    async with httpx.AsyncClient(timeout=2) as hc:
                        r = await hc.post(f"http://{name}-mcp:{port}/mcp", content=b"")
                    return "ok" if r.status_code < 500 else "unreachable"
                except Exception:  # noqa: BLE001
                    return "unreachable"

            for name, port in (("order", 8001), ("aftersales", 8002), ("kb", 8003)):
                checks[f"mcp_{name}"] = await _ping(name, port)
        else:
            checks["mcp"] = "disabled"

        # Milvus：仅显式启用时检测
        s = _gs()
        if s.vector_backend == "milvus":
            checks["milvus"] = "configured_not_verified"
        else:
            checks["milvus"] = "disabled"

        overall = "ok" if all(v in ("ok", "disabled", "configured_not_verified")
                              for v in checks.values()) else "degraded"
        return {"status": overall, "checks": checks}

    # 本地开发：SVC_FRONTEND_DIR 指向前端目录时，由 API 进程直接托管静态页
    # （start.bat 单窗口模式，同源无 CORS 问题；compose 场景由 nginx 托管，不设置此项）
    frontend_dir = os.environ.get("SVC_FRONTEND_DIR", "")
    if frontend_dir and Path(frontend_dir).is_dir():
        from fastapi.staticfiles import StaticFiles

        app.mount("/app", StaticFiles(directory=frontend_dir, html=True), name="spa")

    @app.get("/metrics", include_in_schema=False, tags=["ops"])
    async def prometheus_metrics() -> Response:
        from fastapi import Response as _Resp

        from smartsvc.infra import metrics

        return _Resp(content=metrics.render(), media_type="text/plain; version=0.0.4")

    return app


app = create_app()
