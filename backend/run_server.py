"""跨平台服务启动器。

Windows: uvicorn CLI 的 loop=auto 在 win32 强制 ProactorEventLoop，
与 psycopg async（PG Checkpointer）不兼容 → 显式 loop="none" 使
WindowsSelectorEventLoopPolicy 生效（本文件顶部设置）。
Linux 容器：默认 selector，无此问题；仍统一走本入口保持行为一致。
"""
import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import os

import uvicorn  # noqa: E402

from smartsvc.config import get_settings  # noqa: E402

if __name__ == "__main__":
    loop = "none" if sys.platform == "win32" else "auto"
    port = int(os.environ.get("SVC_PORT", "8100"))
    cfg = uvicorn.Config("smartsvc.main:app", port=port, host=os.environ.get("SVC_HOST", "127.0.0.1"),
                         loop=loop, log_level="info")
    uvicorn.Server(cfg).run()
