"""Smoke-test demand warming with a disposable local database and zero provider HTTP.

From backend/, set GASWISE_BENCHMARK_DSN to a loopback PostgreSQL URL with
CREATEDB and run uv run python ../scripts/smoke/check_hot_refresh_runtime.py.
"""
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import h3

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from gaswise.contracts.common import Point  # noqa: E402
from gaswise.contracts.sources import GooglePriceSearch  # noqa: E402
from gaswise.infrastructure.provider_runtime.budget import RequestBudget  # noqa: E402
from gaswise.infrastructure.provider_runtime.context import acquisition_purpose, background_acquisition  # noqa: E402
from gaswise.infrastructure.provider_runtime.gate import SourceGate  # noqa: E402
from gaswise.modules.acquisition.public.types import AcquisitionPorts  # noqa: E402
from gaswise.providers.storage.postgres import PostgresPricingCache  # noqa: E402
from gaswise.services.pricing.demand_refresh import DemandQueryRefresh  # noqa: E402
from gaswise.services.pricing.shared_cache import SharedPricingCache  # noqa: E402

LIMITS = {"waze": 10}


@asynccontextmanager
async def database():
    url = urlsplit(os.environ["GASWISE_BENCHMARK_DSN"])
    if (url.hostname not in {"127.0.0.1", "::1"} or url.scheme not in {"postgres", "postgresql"}
            or url.query or url.fragment):
        raise ValueError("Expected a loopback PostgreSQL URL without options")
    name = "gaswise_demand_" + uuid4().hex
    async with AsyncExitStack() as stack:
        admin = await asyncpg.connect(url.geturl())
        stack.push_async_callback(admin.close)
        await admin.execute(f"CREATE DATABASE {name}")
        stack.push_async_callback(admin.execute, f"DROP DATABASE {name}")
        store = await PostgresPricingCache.connect(url._replace(path="/" + name).geturl())
        stack.push_async_callback(store.close)
        yield store


class SyntheticWaze:
    def __init__(self, store):
        self.budget = RequestBudget(store, LIMITS)
        self.calls = []

    async def stations(self, query, *, all_fuels=False):
        await self.budget.before("waze")
        self.calls.append((query, all_fuels, background_acquisition.get(), acquisition_purpose.get()))
        return []


async def check_fencing(store):
    # The same owner can reacquire an expired lease. Only its new generation may finish.
    owner = "smoke"
    first = await store.claim_warm_query(owner, ["waze"])
    assert first and "raw_key" not in first
    expire = "UPDATE gaswise.warm_cells SET lease_until=now()-interval '1 second'"
    await store.pool.execute(expire)
    assert not await store.finish_warm_query(first["key"], owner, 900, None, generation=first["lease_generation"])
    second = await store.claim_warm_query(owner, ["waze"])
    assert second and second["lease_generation"] > first["lease_generation"]
    assert not await store.finish_warm_query(first["key"], owner, 900, None, generation=first["lease_generation"])
    assert await store.claim_warm_query("other", ["waze"]) is None
    await store.pool.execute(expire)


async def check_refresh(store, gate):
    cell = h3.latlng_to_cell(34, -118, 7)
    lat, lng = h3.cell_to_latlng(cell)
    query = GooglePriceSearch(origin=Point(lat=lat, lng=lng), fuel_type="regular", radius_meters=5000)
    raw_key = "waze:all-fuels-v1:" + query.model_dump_json()
    provider = SyntheticWaze(store)
    ports = AcquisitionPorts(shared_cache=gate.shared_cache, gate=gate, gasbuddy=None, maps_web=None, waze=provider)
    gate.demand_refresh = DemandQueryRefresh(ports, limits=LIMITS)
    fine = query.model_copy(update={"origin": Point(lat=34.000001, lng=-118.000001)})
    await gate.demand_refresh.observe("waze", "waze:all-fuels-v1:" + fine.model_dump_json())
    assert not await store.pool.fetchval("SELECT EXISTS (SELECT FROM gaswise.warm_cells)")
    await gate.cached(raw_key, lambda: provider.stations(query, all_fuels=True))

    row = await store.pool.fetchrow("SELECT descriptor, expires_at, request_cost FROM gaswise.warm_cells")
    assert row and row["request_cost"] == 3
    assert json.loads(row["descriptor"]) == {
        "v": 1, "cell": cell, "radius": 5000, "fuel": "regular", "all_fuels": True,
    }
    assert not await store.pool.fetchval("SELECT EXISTS (SELECT FROM gaswise.warm_queries)")
    due = "UPDATE gaswise.warm_cells SET next_due=now()-interval '1 second'"
    stale = "UPDATE gaswise.query_cache SET fresh_until=now()-interval '1 second'"
    await store.pool.execute(due)
    await store.pool.execute(stale)
    await check_fencing(store)

    # Reconstruct from durable demand after replacing the original scheduler.
    worker = DemandQueryRefresh(ports, limits=LIMITS)
    assert await worker.step("waze")
    assert provider.calls == [(query, True, False, "demand"), (query, True, True, "demand")]
    assert not background_acquisition.get()
    state = await store.budget_state("waze")
    assert state["used"] == 2 and state["background_used"] == 1
    assert state["background_usage"]["demand"] == 1
    assert await store.pool.fetchval("""
        SELECT last_success_at IS NOT NULL AND lease_owner IS NULL AND expires_at=$1
        FROM gaswise.warm_cells
    """, row["expires_at"])
    assert await store.pool.fetchval("SELECT count(*) FROM gaswise.query_cache WHERE fresh_until>now()") == 1

    # A fresh scheduler has no local cooldown. Only the shared budget should defer it.
    await store.pool.execute(due)
    await store.pool.execute(stale)
    await store.pool.execute("UPDATE gaswise.source_limits SET request_count=5 WHERE source='waze'")
    paused = DemandQueryRefresh(ports, limits=LIMITS)
    assert not await paused.step("waze")
    assert (await paused.status())["sources"]["waze"]["deferred"] == 1
    assert len(provider.calls) == 2


async def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable smoke assertions")
    async with database() as store:
        gate = SourceGate(SharedPricingCache(store))
        try:
            await check_refresh(store, gate)
        finally:
            await gate.close()
    print(json.dumps({"runtime_background_context": True, "shared_actual_request_counter": True,
                      "adaptive_pressure_pause": True, "stale_owner_rejected": True, "public_cell": True,
                      "provider_http_requests": 0, "evidence": "disposable loopback PostgreSQL"}))


if __name__ == "__main__":
    asyncio.run(main())
