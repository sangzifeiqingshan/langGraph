"""验证 PG Checkpointer 真实可用：setup + 写读 checkpoint + list。"""
import asyncio
import sys

# Windows: psycopg async 不支持 ProactorEventLoop，需 SelectorEventLoop（Linux 容器默认即 selector）
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
DSN = "postgresql://app_rw:app_rw@127.0.0.1:55432/smartsvc"


async def main():
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async with AsyncPostgresSaver.from_conn_string(DSN) as saver:
        await saver.setup()   # 建表（幂等）
        cfg = {"configurable": {"thread_id": "verify-pg-checkpoint",
                                "checkpoint_ns": "", "checkpoint_id": None}}
        snap = {"v": 1, "msg": "hello checkpoint"}
        checkpoint = {"v": 4, "id": "ck-verify-1", "ts": "2026-11-11T00:00:00Z",
                      "channel_values": snap, "channel_versions": {"ch": 1},
                      "versions_seen": {"node": {"ch": 0}}}
        await saver.aput(cfg, checkpoint, {"step": 0}, {"ch": 2})
        got = await saver.aget(cfg)
        assert got is not None, "aget 返回空"
        print("PG Checkpointer 读写验证: OK")
        items = [c async for c in saver.alist(cfg)]
        print("alist:", len(items), "条")
    # 再开一个独立连接读（模拟另一 worker）
    async with AsyncPostgresSaver.from_conn_string(DSN) as saver2:
        got2 = await saver2.aget(cfg)
        assert got2 is not None
        print("跨连接读取（多 worker 视角）: OK")


if __name__ == "__main__":
    asyncio.run(main())
