"""Offline, reproducible architecture baseline (Architecture V2 work package V2-00).

Measures Smart search with the fake providers from ``backend/tests/support`` and no
network, so runs before and after a refactor compare like with like:

- cold and warm Smart search latency (P50/P95) and rerank latency;
- upstream provider calls per search, counted on the fakes;
- shared pricing-cache store calls per search, counted on an in-memory store;
- optional frontend per-chunk JS size (raw and gzip) from ``npm run build``.

PostgreSQL is not measured; the store is in memory. ``pricing_baseline.py`` is the
live counterpart against a running service. Run from ``backend/``::

    uv run python ../scripts/diagnostics/architecture_baseline.py
    uv run python ../scripts/diagnostics/architecture_baseline.py --runs 200 --skip-frontend

Prints JSON to stdout. Workload parameters are echoed under ``workload``.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import platform
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
sys.path.insert(0, str(BACKEND))

from gaswise.contracts.common import Point  # noqa: E402
from gaswise.contracts.smart import RankOptions, SmartRerank, SmartSearch  # noqa: E402
from gaswise.domain.pricing.cache_port import CachedQuery  # noqa: E402
from gaswise.services.pricing.shared_cache import SharedPricingCache  # noqa: E402
from gaswise.services.pricing.smart import SmartService  # noqa: E402
from tests.support.smart import CountingProvider, MapsInventory, RawGasBuddy, WazeQuotes  # noqa: E402

ORIGIN = Point(lat=34, lng=-118)


class MemoryStore:
    """In-memory PricingCacheStore that counts every method call."""

    def __init__(self):
        self.entries, self.owners, self.calls = {}, {}, Counter()

    def _hit(self, name):
        self.calls[name] += 1

    async def read(self, key):
        self._hit("read")
        return self.entries.get(key)

    async def claim(self, key, source, owner):
        self._hit("claim")
        if key in self.owners:
            return False
        self.owners[key] = owner
        return True

    async def save(self, key, source, owner, payload, fresh_seconds):
        self._hit("save")
        self.entries[key] = CachedQuery(payload, True, True, datetime.now(UTC))
        return self.entries[key].fetched_at

    async def fail(self, key, owner, reason):
        self._hit("fail")

    async def renew(self, key, owner):
        self._hit("renew")
        return self.owners.get(key) == owner

    async def release(self, key, owner):
        self._hit("release")
        if self.owners.get(key) == owner:
            self.owners.pop(key)

    async def observe(self, stations):
        self._hit("observe")

    async def mappings(self, source, ids):
        self._hit("mappings")
        return {}

    async def nearby_inventory(self, origin, radius):
        self._hit("nearby_inventory")
        return []

    async def payment_history(self, canonical_ids, fuel_types):
        self._hit("payment_history")
        return {}

    async def cleanup(self):
        self._hit("cleanup")


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, round((len(ordered) - 1) * fraction))], 3)


def stats(values):
    return {"p50": percentile(values, 0.5), "p95": percentile(values, 0.95),
            "min": round(min(values), 3), "max": round(max(values), 3)}


def provider_calls(fakes):
    return {name: (fake.searches + fake.routes if name == "router" else fake.calls) for name, fake in fakes.items()}


def diff(after, before):
    return {key: after.get(key, 0) - before.get(key, 0) for key in sorted(set(after) | set(before))}


async def measure_backend(runs, calculate_routes):
    fakes = {"maps_web": MapsInventory(), "gasbuddy": RawGasBuddy(), "waze": WazeQuotes(),
             "router": CountingProvider()}
    store = MemoryStore()
    service = SmartService(b"baseline", "prices_only", maps_web=fakes["maps_web"], gasbuddy=fakes["gasbuddy"],
                           waze=fakes["waze"], router=fakes["router"])
    service.shared_cache = SharedPricingCache(store)
    query = SmartSearch(origin=ORIGIN, calculate_routes=calculate_routes, allow_unknown_payment=True, mpg="25")

    async def timed(operation):
        before_p, before_s = provider_calls(fakes), dict(store.calls)
        started = time.perf_counter()
        result = await operation()
        elapsed = (time.perf_counter() - started) * 1000
        await asyncio.gather(*service.shared_cache.tasks)
        return result, elapsed, diff(provider_calls(fakes), before_p), diff(dict(store.calls), before_s)

    try:
        cold, cold_ms, cold_providers, cold_storage = await timed(lambda: service.search(query))
        warm_ms, warm_providers, warm_storage = [], Counter(), Counter()
        for _ in range(runs):
            _, ms, providers, storage = await timed(lambda: service.search(query))
            warm_ms.append(ms)
            warm_providers.update(providers)
            warm_storage.update(storage)
        rerank = SmartRerank(snapshot=cold.snapshot, signature=cold.signature,
                             options=RankOptions(strategy="best_value", time_value_per_hour="60"))
        rerank_ms, rerank_providers, rerank_storage = [], Counter(), Counter()
        for _ in range(runs):
            _, ms, providers, storage = await timed(lambda: service.rerank(rerank))
            rerank_ms.append(ms)
            rerank_providers.update(providers)
            rerank_storage.update(storage)
    finally:
        await service.close()

    def per_run(counter):
        return {key: round(value / runs, 3) for key, value in sorted(counter.items())}

    return {
        "candidates": {"stations": len(cold.snapshot.stations),
                       "ranked": len(cold.ranking.results)},
        "cold_search": {"ms": round(cold_ms, 3), "provider_calls": cold_providers,
                        "provider_calls_total": sum(cold_providers.values()),
                        "storage_calls": cold_storage, "storage_calls_total": sum(cold_storage.values()),
                        "reported_upstream_calls": cold.upstream_calls},
        "warm_search": {"ms": stats(warm_ms), "provider_calls_per_search": per_run(warm_providers),
                        "storage_calls_per_search": per_run(warm_storage),
                        "storage_calls_total_per_search": round(sum(warm_storage.values()) / runs, 3)},
        "rerank": {"ms": stats(rerank_ms), "provider_calls_per_rerank": per_run(rerank_providers),
                   "storage_calls_per_rerank": per_run(rerank_storage)},
    }


def measure_frontend():
    try:
        build = subprocess.run(["npm", "run", "build"], cwd=FRONTEND, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"status": "skipped", "reason": type(error).__name__}
    if build.returncode != 0:
        return {"status": "failed", "reason": build.stderr.strip().splitlines()[-1:] or ["build failed"]}
    chunks = []
    for path in sorted((FRONTEND / "dist").rglob("*.js")):
        data = path.read_bytes()
        chunks.append({"file": str(path.relative_to(FRONTEND / "dist")), "bytes": len(data),
                       "gzip_bytes": len(gzip.compress(data, compresslevel=9, mtime=0))})
    return {"status": "ok", "chunk_count": len(chunks),
            "total_bytes": sum(row["bytes"] for row in chunks),
            "total_gzip_bytes": sum(row["gzip_bytes"] for row in chunks),
            "chunks": sorted(chunks, key=lambda row: -row["gzip_bytes"])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=100, help="Warm searches and reranks to time.")
    parser.add_argument("--no-routes", action="store_true", help="Skip route calculation in the workload.")
    parser.add_argument("--skip-frontend", action="store_true", help="Do not run the frontend build.")
    args = parser.parse_args()
    runs = max(1, args.runs)

    result = {
        "schema": "architecture-baseline/1",
        "workload": {
            "mode": "prices_only",
            "fakes": "tests.support.smart: MapsInventory, RawGasBuddy, WazeQuotes, CountingProvider(router)",
            "store": "in-memory counting PricingCacheStore (no PostgreSQL)",
            "origin": ORIGIN.model_dump(), "calculate_routes": not args.no_routes, "runs": runs,
            "coverage": ["google_maps_web", "gasbuddy_web", "waze"],
            "python": platform.python_version(),
        },
        "backend": asyncio.run(measure_backend(runs, not args.no_routes)),
        "postgres": {"status": "skipped",
                     "reason": "not measured offline" if not os.environ.get("GASWISE_DATABASE_URL")
                     else "DATABASE_URL set but SQL measurement is not implemented; store is in memory"},
        "frontend": {"status": "skipped", "reason": "--skip-frontend"} if args.skip_frontend
        else measure_frontend(),
    }
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
