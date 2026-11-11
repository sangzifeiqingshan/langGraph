"""thread_lock 并发测试（P2-7）：同 thread 并发请求的串行化与互斥。

语义（03 §20.8）：同 thread 并发的第二个请求**立即拒绝**（ThreadBusy → HTTP 409），
SQLite（进程内 Lock）与 PG（pg_try_advisory_lock）行为一致。
"""
from __future__ import annotations

import asyncio

import pytest

from smartsvc.infra.db.session import ThreadBusy, thread_lock


@pytest.mark.concurrency
async def test_concurrent_same_thread_second_is_rejected():
    """两个协程同时进入同一 thread：第二个立即 ThreadBusy，不排队。"""
    entered: list[int] = []

    async def use(idx: int):
        async with thread_lock("mutex-thread"):
            entered.append(idx)
            await asyncio.sleep(0.05)   # 持锁窗口，确保第二个协程在期间尝试

    results = await asyncio.gather(use(1), use(2), return_exceptions=True)
    assert len(entered) == 1, entered
    rejected = [r for r in results if isinstance(r, ThreadBusy)]
    assert len(rejected) == 1, results
    assert "mutex-thread" in str(rejected[0])


@pytest.mark.concurrency
async def test_thread_lock_releases_on_error():
    """持锁协程抛异常后锁必须被释放，后续协程仍能进入。"""
    entered: list[int] = []

    async def failing():
        async with thread_lock("err-thread"):
            entered.append(1)
            raise RuntimeError("boom")

    async def follow_up():
        await asyncio.sleep(0.02)
        async with thread_lock("err-thread"):
            entered.append(2)

    results = await asyncio.gather(failing(), follow_up(), return_exceptions=True)
    assert isinstance(results[0], RuntimeError)
    assert entered == [1, 2]


@pytest.mark.concurrency
async def test_thread_lock_different_threads_are_independent():
    """不同 thread 的锁互不影响（可并行处理不同会话）。"""
    done: list[int] = []

    async def use(name: str, idx: int):
        async with thread_lock(name):
            done.append(idx)
            await asyncio.sleep(0.05)

    await asyncio.gather(use("t-a", 1), use("t-b", 2))
    assert sorted(done) == [1, 2]


@pytest.mark.concurrency
async def test_thread_lock_reentrant_same_coroutine_is_rejected():
    """同一协程内重复进入同一 thread 锁：也按互斥拒绝（防嵌套死锁）。"""
    async def nested():
        async with thread_lock("nested-thread"):
            async with thread_lock("nested-thread") as _inner:
                pass

    with pytest.raises(ThreadBusy):
        await nested()
