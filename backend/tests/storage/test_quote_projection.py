"""Compare cache and projected smart results against the same public observations."""

import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

from gaswise.app.settings import Settings
from gaswise.contracts.common import Point, Station
from gaswise.contracts.smart import SmartSearch
from gaswise.infrastructure.observability import logger
from gaswise.modules.pricing.adapters.latest import LatestQuotes
from gaswise.providers.storage.postgres import PostgresPricingCache
from gaswise.services.pricing.quote_projection import project
from gaswise.services.pricing.shared_cache import SharedPricingCache
from gaswise.services.pricing.smart import SmartService
from tests.golden.support import normalize, plain
from tests.support.smart import CountingProvider, MapsInventory, RawGasBuddy, WazeQuotes

DSN = os.environ.get("GASWISE_TEST_DATABASE_URL")


def test_read_switches_default_off(monkeypatch):
    for name in ("GASWISE_QUOTES_SHADOW", "GASWISE_QUOTES_READ_MODEL"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    assert not settings.quotes_read_model and not settings.quotes_shadow


def test_projection_rechecks_age_and_never_blends_terms():
    now = datetime.now(UTC)
    station = Station(id="one", location=Point(lat=34, lng=-118), source="fixture", name="One",
                      fuel_type="regular", payment_type="cash", price_per_gallon="4", fetched_at=now)
    payload = station.model_dump(mode="json")
    assert project([station], {}) == []
    expired = dict(payload, fetched_at=(now - timedelta(hours=7)).isoformat())
    assert project([station], {0: (expired, None, True)}) == []
    with pytest.raises(ValueError, match="key mismatch"):
        project([station], {0: (dict(payload, payment_type="credit"), None, True)})


@pytest.mark.skipif(not DSN, reason="Requires a PostgreSQL test role with CREATEDB")
async def test_postgres_search_parity_and_shadow_divergence(monkeypatch):
    name = "gw_projection_" + uuid4().hex
    admin = await asyncpg.connect(DSN)
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            url = urlsplit(DSN)._replace(path="/" + name).geturl()
            store = await PostgresPricingCache.connect(url)
            try:
                assert await store.pool.fetchval("SELECT current_database()") == name
                await compare_searches(store, monkeypatch)
            finally:
                await store.close()
        finally:
            await admin.execute(f"DROP DATABASE {name}")
    finally:
        await admin.close()


async def compare_searches(store, monkeypatch):
    maps, gas, waze, router = MapsInventory(), RawGasBuddy(), WazeQuotes(), CountingProvider()
    cache = SharedPricingCache(store)
    service = SmartService(b"test", "prices_only", shared_cache=cache, maps_web=maps,
                           gasbuddy=gas, waze=waze, router=router)
    events = []
    monkeypatch.setattr(logger, "info", lambda message: events.append(json.loads(message)))
    query = SmartSearch(origin=Point(lat=34, lng=-118), calculate_routes=True,
                        fuel_type="premium", allow_unknown_payment=True, mpg="25")
    try:
        await service.search(query)
        inventory = AsyncMock(wraps=cache.nearby_inventory)
        monkeypatch.setattr(cache, "nearby_inventory", inventory)
        original = await service.search(query)
        inventory.assert_awaited_once()
        assert len(original.snapshot.stations) == 3
        calls = maps.calls, gas.calls, waze.calls, router.routes
        cache.quote_reader = LatestQuotes(store.pool)
        cache.shadow = True
        shadow = await service.search(query)
        assert events[-1]["differences"] == []
        cache.shadow = False
        projected = await service.search(query)
        assert normalize(plain(original)) == normalize(plain(shadow)) == normalize(plain(projected))

        station = next(s for s in original.snapshot.stations if s.source == "google_maps_web")
        updated = station.model_copy(update={"price_per_gallon": Decimal("4.11"),
                                             "fetched_at": datetime.now(UTC),
                                             "price_updated_at": datetime.now(UTC)})
        await store.observe([updated])
        cache.shadow = True
        unchanged = await service.search(query)
        assert "price" in events[-1]["differences"]
        assert set(events[-1]["differences"]) <= {"price", "time", "ranking"}
        assert events[-1]["ms"] >= 0
        assert next(s for s in unchanged.snapshot.stations if s.source == station.source).price_per_gallon == station.price_per_gallon
        cache.shadow = False
        async def unexpected_repeat_write(stations):
            pytest.fail("A newer projected price must not cause an older observation to be rewritten")

        monkeypatch.setattr(cache, "observe", unexpected_repeat_write)
        latest = await service.search(query)
        winner = next(s for s in latest.snapshot.stations if s.source == station.source)
        assert (winner.price_per_gallon, winner.price_updated_at) == (updated.price_per_gallon, updated.price_updated_at)
        await store.stations.merge_alias(station.canonical_id, "google_places:replacement")
        aliased = await service.search(query)
        assert next(s for s in aliased.snapshot.stations if s.source == station.source).canonical_id == "google_places:replacement"
        assert calls == (maps.calls, gas.calls, waze.calls, router.routes)
    finally:
        await service.close()
