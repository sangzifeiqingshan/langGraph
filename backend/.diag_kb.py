import asyncio
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, "D:/software/langGraph/backend/src")
import os
os.environ["SVC_ENV"] = "test"
os.environ["SVC_DATABASE_DSN"] = "sqlite+aiosqlite:///D:/software/langGraph/backend/.diag.db"
os.environ["SVC_LLM_API_KEY"] = ""
os.environ["SVC_LLM_BASE_URL"] = ""


async def main():
    from smartsvc.infra.db.session import init_schema, session_scope, reset_engine
    from smartsvc.infra.seed import seed
    await init_schema()
    async with session_scope() as s:
        await seed(s)

    from smartsvc.graph.builder import get_graph, graph_config
    from smartsvc.graph.state import new_state
    graph = await get_graph()
    state = new_state(thread_id="diag-kb", run_id="d1", user_id=1,
                      user_input="请问无理由退货政策是什么",
                      conversation_id="diag-kb")
    out = await graph.ainvoke(state, config=graph_config("diag-kb"))
    print("route:", out.get("route"))
    print("answer:", (out.get("final_answer") or "")[:150])
    print("errors:", out.get("errors"))
    await reset_engine()


if __name__ == "__main__":
    asyncio.run(main())
