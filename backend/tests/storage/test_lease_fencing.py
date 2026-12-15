"""PostgreSQL stale-worker tests with no upstream requests or wall-clock sleeps."""
import os
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

from gaswise.providers.storage.postgres import PostgresPricingCache

DSN = os.environ.get("GASWISE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="Requires disposable PostgreSQL with CREATEDB")


@pytest.fixture
async def store():
    # Claims pick any due job in the queue, so isolate even from other tests.
    name = "gw_fence_" + uuid4().hex
    admin = await asyncpg.connect(DSN)
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            db = await PostgresPricingCache.connect(urlsplit(DSN)._replace(path="/" + name).geturl())
            try:
                yield db
            finally:
                await db.close()
        finally:
            await admin.execute(f"DROP DATABASE {name}")
    finally:
        await admin.close()


async def test_restarted_base_worker_cannot_finish_prior_attempt(store):
    await store.pool.execute("""
        INSERT INTO gaswise.base_collection_jobs(id,base,source,fuel,descriptor)
        VALUES('job','la','maps','regular','{}')
    """)
    _, first = await store.claim_base_job("same-worker", ["maps"])
    await store.pool.execute("UPDATE gaswise.base_collection_jobs SET lease_until=now()")
    assert not await store.record_base_failure_diagnostic("job", "same-worker", "late", generation=first)
    name = await store.pool.fetchval("SELECT current_database()")
    restarted = await PostgresPricingCache.connect(urlsplit(DSN)._replace(path="/" + name).geturl())
    try:
        _, second = await restarted.claim_base_job("same-worker", ["maps"])
        assert second == first + 1
        assert not await store.finish_base_job("job", "same-worker", 60, "late", 0, 0, generation=first)
        assert not await store.record_base_failure_diagnostic("job", "same-worker", "late", generation=first)
        assert await restarted.finish_base_job("job", "same-worker", 60, None, 2, 1, generation=second)
        assert not await restarted.finish_base_job("job", "same-worker", 60, None, 0, 0, generation=second)
        rows = await store.pool.fetch("SELECT outcome,quote_count FROM gaswise.collection_runs ORDER BY id")
        assert [tuple(row) for row in rows] == [("interrupted", 0), ("success", 2)]
        assert not await store.pool.fetchval("SELECT last_failure_code FROM gaswise.base_collection_jobs")
    finally:
        await restarted.close()


async def test_expiry_mid_completion_rolls_back_journal_and_outbox(store, monkeypatch):
    await store.pool.execute("""
        INSERT INTO gaswise.base_collection_jobs(id,base,source,fuel,descriptor)
        VALUES('job','la','maps','regular','{}')
    """)
    _, generation = await store.claim_base_job("worker", ["maps"])
    append = store.acquisition._append_collection_run

    async def expire_after_append(connection, *args):
        outcome = await append(connection, *args)
        await connection.execute("UPDATE gaswise.base_collection_jobs SET lease_until=clock_timestamp()")
        return outcome

    monkeypatch.setattr(store.acquisition, "_append_collection_run", expire_after_append)
    assert not await store.finish_base_job("job", "worker", 60, "collection_failed", 0, 0, generation=generation)
    assert not await store.pool.fetchval("SELECT count(*) FROM gaswise.collection_runs")
    assert not await store.pool.fetchval("SELECT count(*) FROM gaswise.collection_notifications")


async def test_demand_and_patrol_reject_expired_and_reused_owner(store):
    key = "a" * 64
    descriptor = '{"v":1,"cell":"8729a0a49ffffff","radius":5000,"fuel":"regular","detail":3}'
    await store.observe_warm_query(key, "maps", descriptor, 0, 4)
    await store.pool.execute("""
        INSERT INTO gaswise.discovery_patrol(source,cell_id,radius_meters,descriptor)
        VALUES('maps','cell',800,'{}')
    """)
    first = await store.claim_warm_query("worker", ["maps"])
    assert first["descriptor"] == descriptor
    patrol = await store.claim_inventory_patrol("worker")
    await store.pool.execute("UPDATE gaswise.warm_cells SET lease_until=now()")
    await store.pool.execute("UPDATE gaswise.discovery_patrol SET lease_until=now()")

    async def stale_finishes_rejected():
        assert not await store.finish_warm_query(key, "worker", 900, generation=first["lease_generation"])
        assert not await store.finish_inventory_patrol(patrol, "worker", True, generation=patrol["lease_generation"])

    await stale_finishes_rejected()
    next_warm = await store.claim_warm_query("worker", ["maps"])
    next_patrol = await store.claim_inventory_patrol("worker")
    assert next_warm["lease_generation"] == first["lease_generation"] + 1
    assert next_patrol["lease_generation"] == patrol["lease_generation"] + 1
    await stale_finishes_rejected()
    assert await store.finish_warm_query(key, "worker", 900, generation=next_warm["lease_generation"])
    assert await store.finish_inventory_patrol(next_patrol, "worker", True, generation=next_patrol["lease_generation"])


async def test_expired_cache_owner_cannot_postpone_refresh(store):
    key = "a" * 64
    assert await store.claim(key, "maps", "old")
    await store.pool.execute("UPDATE gaswise.query_cache SET lease_until=now()")
    await store.fail(key, "old", "timeout")
    await store.release(key, "old")
    assert not await store.pool.fetchval("SELECT failure_code FROM gaswise.query_cache")
    assert await store.claim(key, "maps", "new")


async def test_expired_alerts_cannot_enqueue_or_disable_and_push_can_retry(store):
    await store.create_alert_installation("id", "token", "endpoint", b"secret", "UTC", "en")
    await store.set_alert_watch("id", "token", True, "canonical", "maps", "one", "Station",
                                "regular", "cash", "condition", 10, 10)
    watch = await store.pool.fetchval("UPDATE gaswise.alert_watches SET lease_owner='old',lease_until=now() RETURNING id")
    assert not await store.finish_alert_candidate(watch, "old", "observation", {"tag": "drop"}, "push")
    assert not await store.pool.fetchval("SELECT count(*) FROM gaswise.alert_inbox")
    assert not await store.pool.fetchval("SELECT count(*) FROM gaswise.alert_outbox")
    assert await store.queue_alert_test("id", "token", "en")
    notice = await store.claim_alert_notice("old")
    await store.pool.execute("UPDATE gaswise.alert_outbox SET lease_until=now()")
    for options in ({"permanent": True}, {"retry": True}, {}):
        await store.finish_alert_notice(notice["id"], "old", **options)
    retry = await store.claim_alert_notice("new")
    assert retry["id"] == notice["id"]
    await store.finish_alert_notice(retry["id"], "new")
    assert not await store.claim_alert_notice("third")
    assert await store.pool.fetchval("SELECT attempts FROM gaswise.alert_outbox") == 2


async def test_collection_notice_requires_live_lease(store):
    await store.pool.execute("""
        INSERT INTO gaswise.collection_notifications(dedupe_key,kind,payload) VALUES ('run:1','failure','{}')
    """)
    row = await store.claim_collection_notice("old")
    await store.pool.execute("UPDATE gaswise.collection_notifications SET lease_until=now()")
    await store.finish_collection_notice(row["id"], "old", message_id=42)
    assert not await store.pool.fetchval("SELECT sent_at FROM gaswise.collection_notifications")
    await store.pool.execute("UPDATE gaswise.collection_notification_clock SET next_at=now()")
    next_row = await store.claim_collection_notice("new")
    await store.finish_collection_notice(next_row["id"], "new", message_id=43)
    assert await store.pool.fetchval("SELECT telegram_message_id FROM gaswise.collection_notifications") == 43


async def test_demand_storage_rejects_raw_requests_and_purges_rollback_rows(store):
    key = "b" * 64
    raw = 'maps:{"origin":{"lat":34,"lng":-118}}'
    cell = '{"v":1,"cell":"8729a0a49ffffff","radius":5000,"fuel":"regular","detail":3}'
    for source, descriptor, cost in (
        ("maps", raw, 4),
        ("maps", cell[:-1] + ',"origin":{"lat":34,"lng":-118}}', 4),
        ("maps", cell[:-1] + ',"pages":1}', 4),
        ("gasbuddy", cell, 4),
        ("maps", cell, 1),
    ):
        with pytest.raises(ValueError):
            await store.observe_warm_query(key, source, descriptor, 900, cost)
    assert not await store.pool.fetchval("SELECT count(*) FROM gaswise.warm_cells")
    await store.pool.execute("""
        INSERT INTO gaswise.warm_queries(key, source, raw_key, next_due) VALUES($1,'maps',$2,now())
    """, key, raw)
    assert await store.claim_warm_query("worker", ["maps"]) is None
    await store.cleanup()
    assert not await store.pool.fetchval("SELECT count(*) FROM gaswise.warm_queries")
