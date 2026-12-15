"""PostgreSQL enforces one coherent observation per key and one-hop aliases."""
import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio

from gaswise.contracts.common import Point
from gaswise.domain.pricing.cache_policy import quote_expiry
from gaswise.providers.storage.postgres import PostgresPricingCache

DSN = os.getenv("GASWISE_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.skipif(not DSN, reason="Requires PostgreSQL test connection"),
    pytest.mark.asyncio(loop_scope="module"),
]


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def store():
    db = await PostgresPricingCache.connect(DSN)
    try:
        yield db
    finally:
        await db.close()


def quote(source, fetched, reported, price="4.10", name="initial"):
    return dict(source=source, id="one", name=name, fuel_type="regular", payment_type="cash",
                location={"lat": 34, "lng": -118}, price_per_gallon=price,
                price_updated_at=reported.isoformat() if reported else None, fetched_at=fetched.isoformat())


@pytest.mark.parametrize("before,after,changed,expected", [
    (True, True, False, "replace"),
    (True, True, True, "replace"),
    (True, False, False, "refresh"),
    (True, False, True, "keep"),
    (False, True, False, "replace"),
    (False, True, True, "replace"),
    (False, False, False, "replace"),
    (False, False, True, "replace"),
    (True, "older", True, "keep"),
    (True, "equal", True, "replace"),
    (True, "expired", True, "replace"),
    (False, "out_of_order", True, "keep"),
])
async def test_replacement_preserves_evidence(store, before, after, changed, expected):
    source = "candidate_" + uuid4().hex
    now = datetime.now(UTC)
    start = now - timedelta(minutes=5)
    initial = quote(source, start, start if before else None)
    report = {"older": start - timedelta(minutes=1), "equal": start, "expired": None}.get(after, now if after else None)
    fetched = start - timedelta(seconds=1) if after == "out_of_order" else now
    incoming = quote(source, fetched, report, "4.20" if changed else "4.10", "new")
    async with store.pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        try:
            await store._observe(conn, [initial])
            if after == "expired":
                await conn.execute("UPDATE gaswise.quotes SET expires_at=now() WHERE source=$1", source)
            await store._observe(conn, [incoming])
            row = await conn.fetchrow("SELECT * FROM gaswise.quotes WHERE source=$1", source)
            wanted = incoming if expected == "replace" else initial.copy()
            if expected == "refresh":
                wanted["fetched_at"] = incoming["fetched_at"]
            assert json.loads(row["payload"]) == wanted
            assert row["expires_at"] == quote_expiry(wanted)
            assert row["fetched_at"] == datetime.fromisoformat(wanted["fetched_at"])
            stamp = wanted["price_updated_at"]
            assert row["reported_at"] == (datetime.fromisoformat(stamp) if stamp else None)
            if changed:
                assert await conn.fetchval("SELECT count(*) FROM gaswise.quote_history WHERE source=$1", source) == 2
        finally:
            await tx.rollback()


async def test_alias_chains_flatten_and_history_is_resolved_on_read(store):
    source = "alias_" + uuid4().hex
    old, middle, target, sibling = [f"google_places:{source}_{i}" for i in range(4)]
    now = datetime.now(UTC)
    try:
        async with store.pool.acquire() as conn, conn.transaction():
            await store._observe(conn, [dict(quote(source, now, now), canonical_id=old)])
        await store.stations.merge_alias(old, middle)
        await asyncio.gather(store.stations.merge_alias(middle, target), store.stations.merge_alias(sibling, middle))
        with pytest.raises(ValueError, match="cycle"):
            await store.stations.merge_alias(target, old)
        for key in (old, middle, target, sibling):
            assert await store.stations.resolve_alias(key) == target
            history = await store.price_history(key, "unrelated", "other", "regular", 30)
            assert [o["source"] for o in history["observations"]] == [source]
        payments = await store.payment_history([sibling, target], ["regular"])
        assert payments[sibling][0]["source"] == payments[target][0]["source"] == source
        assert await store.mappings(source, ["one"]) == {"one": target}
        nearby = await store.nearby_inventory(Point(lat=34, lng=-118), 500)
        assert next(row for row in nearby if row["source"] == source)["canonical_id"] == target
        assert await store.pool.fetchval("SELECT canonical_id FROM gaswise.quote_history WHERE source=$1", source) == old
    finally:
        await store.pool.execute("DELETE FROM gaswise.station_aliases WHERE alias_id=ANY($1::text[])",
                                 [old, middle, sibling, target])
        for table in ("stations", "quotes", "quote_history", "quote_daily"):
            await store.pool.execute(f"DELETE FROM gaswise.{table} WHERE source=$1", source)


async def test_recovery_is_opt_in_and_never_overwrites_live_candidates(store, monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts/diagnostics"))
    from rebuild_quotes import recover

    source = "replay_" + uuid4().hex
    now = datetime.now(UTC)
    original = quote(source, now - timedelta(minutes=1), None)
    newer = quote(source, now, now, "4.50")
    async with store.pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute("""
                INSERT INTO gaswise.query_cache(key,source,payload,fetched_at)
                VALUES ($1,$2,$3,now())
            """, uuid4().hex * 2, source, json.dumps({"prices": [original]}))
            query = "SELECT payload FROM gaswise.quotes WHERE source=$1"
            assert (await recover(conn))["inserted"] == 0
            assert not await conn.fetchval(query, source)
            assert (await recover(conn, apply=True))["inserted"] >= 1
            assert json.loads(await conn.fetchval(query, source)) == original
            await store._observe(conn, [newer])
            assert (await recover(conn, apply=True))["inserted"] == 0
            assert json.loads(await conn.fetchval(query, source)) == newer
            # The latest observation came only from enrichment. Never resurrect its older cache entry.
            await conn.execute("DELETE FROM gaswise.quotes WHERE source=$1", source)
            await recover(conn, apply=True)
            assert not await conn.fetchval(query, source)
        finally:
            await tx.rollback()
