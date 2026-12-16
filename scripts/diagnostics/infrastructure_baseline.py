"""SmartService baseline against local PostgreSQL 15+ and delayed synthetic providers.

From backend/, set GASWISE_BENCHMARK_DSN to a loopback compose PostgreSQL URL
with CREATEDB, then run uv run python ../scripts/diagnostics/infrastructure_baseline.py.
Only a fresh random database is benchmarked. No live provider credentials are used.
Pair with frontend_network.py --offline against a demo production build for slow 3G.
"""
import argparse
import asyncio
import json
import os
import resource
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
from architecture_baseline import ORIGIN, stats

from gaswise.contracts.common import Point
from gaswise.contracts.smart import RankOptions, SmartRerank, SmartSearch
from gaswise.domain.ports import ProviderUnavailableError
from gaswise.domain.pricing.collection_bases import BASES
from gaswise.infrastructure.observability import measure
from gaswise.modules.acquisition.public.types import AcquisitionPorts
from gaswise.modules.pricing.adapters.latest import LatestQuotes
from gaswise.providers.storage.postgres import PostgresPricingCache
from gaswise.services.pricing.base_collection import BaseCollection
from gaswise.services.pricing.shared_cache import SharedPricingCache
from gaswise.services.pricing.smart import SmartService
from tests.support.smart import CountingProvider, MapsInventory, RawGasBuddy, WazeQuotes


@asynccontextmanager
async def database():
    url = urlsplit(os.environ["GASWISE_BENCHMARK_DSN"])
    if (url.hostname not in {"127.0.0.1", "::1"} or url.scheme not in {"postgres", "postgresql"}
            or url.query or url.fragment):
        raise ValueError("Expected a loopback PostgreSQL URL without options")
    admin = await asyncpg.connect(url.geturl())
    name = "gaswise_bench_" + uuid4().hex
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            store = await PostgresPricingCache.connect(url._replace(path="/" + name).geturl())
            try:
                yield store
            finally:
                await store.close()
        finally:
            await admin.execute(f"DROP DATABASE {name}")
    finally:
        await admin.close()


class Delayed:
    def __init__(self, provider, delay):
        self.provider = provider
        self.delay = delay
        self.failure = None
        self.calls = 0
        self.started = asyncio.Event()
        self.waiting = 0

    def __getattr__(self, name):
        operation = getattr(self.provider, name)

        async def run(*args, **kwargs):
            self.calls += 1
            self.started.set()
            self.waiting += 1
            try:
                await asyncio.sleep(self.delay)
            finally:
                self.waiting -= 1
            if self.failure:
                raise ProviderUnavailableError(self.failure)
            return await operation(*args, **kwargs)
        return run


async def tuples_read(pool):
    # Force pending per-backend counters out before reading cumulative stats.
    async with AsyncExitStack() as stack:
        connections = [await stack.enter_async_context(pool.acquire()) for _ in range(pool.get_size())]
        await asyncio.gather(*(conn.execute("SELECT pg_stat_force_next_flush()") for conn in connections))
        return await connections[0].fetchval("""
            SELECT coalesce(sum(seq_tup_read + idx_tup_fetch), 0)::bigint
            FROM pg_stat_user_tables WHERE schemaname = 'gaswise'
        """)


def rerank_request(service, snapshot):
    station = snapshot.stations[0]
    candidates = [station.model_copy(update={
        "id": f"fixture-{i}", "canonical_id": f"fixture:{i}",
        "location": Point(lat=34 + (i // 20) * .002, lng=-118 + (i % 20) * .002),
    }) for i in range(200)]
    expanded = snapshot.model_copy(update={"stations": candidates, "estimate_unrouted_routes": True})
    return SmartRerank(snapshot=expanded, signature=service.sign(expanded),
                       options=RankOptions(strategy="best_value", time_value_per_hour="60"))


@asynccontextmanager
async def loop_lag(samples):
    loop = asyncio.get_running_loop()
    interval = .005
    due = loop.time() + interval

    def tick():
        nonlocal due, handle
        now = loop.time()
        samples.append(max(0, now - due) * 1000)
        due = now + interval
        handle = loop.call_at(due, tick)

    handle = loop.call_at(due, tick)
    try:
        yield
    finally:
        handle.cancel()
        if loop.time() >= due:
            samples.append((loop.time() - due) * 1000)


async def benchmark(store, args):
    pool = store.pool
    providers = {name: Delayed(fake, args.delay_ms / 1000) for name, fake in {
        "maps_web": MapsInventory(), "gasbuddy": RawGasBuddy(), "waze": WazeQuotes(),
        "router": CountingProvider(),
    }.items()}
    cache = SharedPricingCache(store, quote_reader=LatestQuotes(pool) if args.quotes != "off" else None,
                               shadow=args.quotes == "shadow")
    service = SmartService(b"benchmark", "prices_only", shared_cache=cache, **providers)
    query = SmartSearch(origin=ORIGIN, calculate_routes=True, allow_unknown_payment=True, mpg="25")
    areas = [query.model_copy(update={"origin": Point(lat=34, lng=-118 + i * .015)})
             for i in range(args.concurrency)]
    output = {"workload": vars(args), "postgres": await pool.fetchval("SHOW server_version"),
              "radius_meters": query.radius_meters, "scenarios": {}}

    async def batches(name, operation, *, reset=None, background=None):
        samples = []
        lag = []
        background_times = []
        before_response = []
        admission = pool.admission
        peaks = [0, 0]

        async def collect():
            started = perf_counter()
            try:
                return await background()
            finally:
                background_times.append((perf_counter() - started) * 1000)

        scanned = 0
        for _ in range(args.runs):
            if reset:
                await pool.execute(reset)
                if reset == COLD:
                    service.gate.cache.clear()
            before = await tuples_read(pool)
            admission.peak[:] = [0, 0]  # Exclude the all-connection stats probes.
            async with asyncio.timeout(30), asyncio.TaskGroup() as group:
                if background:
                    started = providers["maps_web"].started
                    started.clear()
                    job = group.create_task(collect())
                    if args.overlap:
                        # Measure a search arriving during an already admitted fetch.
                        await started.wait()
                with measure("benchmark") as metrics:
                    start = perf_counter()
                    async with loop_lag(lag):
                        results = await operation()
                    elapsed = (perf_counter() - start) * 1000
                if background and args.overlap and providers["maps_web"].waiting:
                    # The collector has not received its fixture yet, so its write
                    # cannot have delayed this foreground search.
                    before_response.append(elapsed)
                if background and not await job:
                    raise RuntimeError("Background collector did not complete a job")
            await asyncio.gather(*cache.tasks)
            peaks = list(map(max, peaks, admission.peak))
            scanned += await tuples_read(pool) - before
            samples.append({"ms": elapsed, "sql_ms": metrics.db_ms, "pool_ms": metrics.pool_ms,
                            "queries": metrics.queries, "providers": metrics.providers,
                            **{key: metrics.cache[key] for key in ("hit", "miss", "stale")}})
            yield results[0]
        output["scenarios"][name] = {
            **{key: stats([sample[key] for sample in samples]) for key in samples[0]},
            "table_tuples_read_per_batch": round(scanned / args.runs, 2),
            "stations": [len(result.snapshot.stations) for result in results],
            "peak_checkouts": {"foreground": peaks[0], "background": peaks[1]},
            "loop_lag_ms": stats(lag) if lag else None,
            "background_ms": stats(background_times) if background_times else None,
            "process_peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss /
                                          (1048576 if sys.platform == "darwin" else 1024), 2),
        }

        if background and args.overlap:
            output["scenarios"][name]["finished_during_provider_delay"] = {
                "count": len(before_response),
                "ms": stats(before_response) if before_response else None,
            }

    async def scenario(name, operation, *, reset=None):
        async for result in batches(name, operation, reset=reset):
            pass
        return result

    def search():
        return asyncio.gather(service.search(query))

    COLD = "DELETE FROM gaswise.query_cache"
    try:
        if not args.contention_only:
            cold = await scenario("cold", search, reset=COLD)
            await scenario("partial", search, reset=COLD + " WHERE source = 'gasbuddy'")
            await scenario("stale", search, reset="UPDATE gaswise.query_cache SET fresh_until = now() - interval '1s'")
            request = rerank_request(service, cold.snapshot)
            calls = sum(fake.calls for fake in providers.values())
            await scenario("rerank_200", lambda: asyncio.gather(service.rerank(request)))
            if sum(fake.calls for fake in providers.values()) != calls or output["scenarios"]["rerank_200"]["queries"]["max"]:
                raise RuntimeError("Rerank issued external calls")
            await scenario("same_area", lambda: asyncio.gather(*(service.search(query) for _ in areas)), reset=COLD)
            await scenario("different_areas", lambda: asyncio.gather(*(service.search(q) for q in areas)), reset=COLD)
            for failure in ("gasbuddy_timeout", "gasbuddy_http_unavailable"):
                providers["gasbuddy"].failure = failure
                result = await scenario(failure, search, reset=COLD)
                if any(s.source.startswith("gasbuddy") for s in result.snapshot.stations):
                    raise RuntimeError("Unexpected quote from unavailable provider")
            providers["gasbuddy"].failure = None
        await pool.execute(COLD)
        await search()
        bases = [key for key in BASES if key != "la"][:args.runs]
        ports = AcquisitionPorts(cache, service.gate, service.gasbuddy, service.maps_web, service.waze)
        collector = BaseCollection(ports, bases, cycle_request_budget=10000)
        await collector.initialize()
        # Adjacent pairs with alternating order reduce bias from host load drift.
        idle = batches("warm", search)
        busy = batches("warm_with_collection", search, background=lambda: collector.step("maps"))
        for index in range(args.runs):
            for stream in ((idle, busy) if index % 2 == 0 else (busy, idle)):
                await anext(stream)
        for stream in (idle, busy):
            await anext(stream, None)  # Finalize per-scenario statistics.
        if any(output["scenarios"][key]["providers"]["max"] for key in ("warm", "warm_with_collection")):
            raise RuntimeError("Warm search unexpectedly called a provider")
        return output
    finally:
        await service.close()
        await cache.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quotes", choices=["off", "shadow", "on"], default="off")
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--contention-only", action="store_true", help="Only run alternating warm and busy pairs")
    parser.add_argument("--overlap", action="store_true", help="Start warm searches during an active Maps fetch")
    parser.add_argument("--delay-ms", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    if not (1 <= args.runs < len(BASES) and 2 <= args.concurrency <= 5 and 0 <= args.delay_ms <= 1000):
        parser.error(f"Use 1–{len(BASES)-1} runs, 2–5 concurrent searches and 0–1000 ms delay")
    async with database() as store:
        print(json.dumps(await benchmark(store, args), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
