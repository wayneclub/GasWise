"""Exercise database guarantees across a process crash without running live providers."""

import asyncio
import multiprocessing
import os
from urllib.parse import urlsplit

from gaswise.domain.ports import ProviderError
from gaswise.providers.storage.postgres import PostgresPricingCache


async def consume_one(store):
    try:
        await store.consume("fixture", 1)
        return True
    except ProviderError as exc:
        assert "budget_exhausted" in str(exc)
        return False


def child_worker(dsn, pipe):
    async def run():
        db = await PostgresPricingCache.connect(dsn)
        claim = await db.claim_base_job("child", ["maps"])
        pipe.send(claim)
        pipe.recv()
        pipe.send(await consume_one(db))
        await asyncio.Event().wait()

    asyncio.run(run())


async def test_shared_budget_and_crash_recovery(store):
    name = await store.pool.fetchval("SELECT current_database()")
    dsn = urlsplit(os.environ["GASWISE_TEST_DATABASE_URL"])._replace(path="/" + name).geturl()
    await store.pool.execute("""
        INSERT INTO gaswise.base_collection_jobs(id,base,source,fuel,descriptor)
        VALUES('job','la','maps','regular','{}')
    """)
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=child_worker, args=(dsn, child))
    process.start()
    child.close()
    try:
        async with asyncio.timeout(20):
            job, generation = await asyncio.to_thread(parent.recv)
            assert job == "job"
            assert await store.claim_base_job("parent", ["maps"]) is None
            parent.send("start")
            results = await asyncio.gather(consume_one(store), asyncio.to_thread(parent.recv))
            assert sum(results) == 1
    finally:
        parent.close()
        if process.is_alive():
            process.kill()
        await asyncio.to_thread(process.join, 5)
        assert not process.is_alive()
        process.close()

    assert await store.claim_base_job("parent", ["maps"]) is None
    await store.pool.execute("UPDATE gaswise.base_collection_jobs SET lease_until=now()")
    assert await store.claim_base_job("parent", ["maps"]) == ("job", generation + 1)
    assert not await store.finish_base_job("job", "child", 60, None, 1, 1, generation=generation)
    assert await store.finish_base_job("job", "parent", 60, None, 1, 1, generation=generation + 1)
