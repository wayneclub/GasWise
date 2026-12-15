"""Saturate the real pool with held connections rather than simulated SQL delays."""

import asyncio
from contextlib import AsyncExitStack

from gaswise.app.bootstrap import run_in_background
from gaswise.infrastructure.observability import job
from gaswise.infrastructure.workload import background


async def test_worker_saturation_reserves_foreground_and_shutdown_drains_waiters(store):
    pool = store.pool
    limit = pool.admission.background_limit
    assert limit == 3
    occupied = asyncio.Queue()
    hold = asyncio.Event()

    async def worker():
        async with pool.acquire() as connection:
            await occupied.put(await connection.fetchval("SELECT 1"))
            await hold.wait()

    async with asyncio.timeout(5), AsyncExitStack() as workers:
        tasks = [run_in_background(workers, worker()) for _ in range(limit + 2)]
        for _ in range(limit):
            assert await occupied.get() == 1
        assert not background.get()
        async with AsyncExitStack() as foreground:
            for _ in range(pool.get_max_size() - limit):
                await foreground.enter_async_context(pool.acquire())
            assert pool.admission.checked_out == [7, 3]
            assert occupied.empty()
    assert all(task.done() for task in tasks)
    assert pool.admission.checked_out == [0, 0]
    assert pool.admission.workers == 0
    assert await pool.fetchval("SELECT 1") == 1


async def test_background_job_makes_progress_with_continuous_foreground_load(store):
    pool = store.pool

    @job("maintenance")
    async def work():
        assert background.get()
        async with pool.acquire():
            assert pool.admission.checked_out == [1, 1]
        return True

    async with asyncio.timeout(2), pool.acquire():
        await work()
        assert not background.get()
