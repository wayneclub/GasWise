"""Verify installation isolation and signing generation changes against PostgreSQL."""

import asyncio
import hmac
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from pydantic import ValidationError

from gaswise.app.bootstrap import build_services
from gaswise.app.runtime import ProviderOverrides
from gaswise.app.settings import Settings
from gaswise.contracts.common import Point
from gaswise.contracts.search import RankOptions
from gaswise.contracts.smart import SmartRerank, SmartSearch
from gaswise.domain.ports import InvalidSnapshotSignatureError
from gaswise.services.pricing.signer import SnapshotSigner, snapshot_bytes
from gaswise.services.pricing.smart import SmartService
from tests.support.smart import CountingProvider


@pytest.mark.parametrize("settings", [{"environment": "production"}, {"snapshot_key_version": 2}])
def test_persistent_signing_requires_database(settings):
    with pytest.raises(ValidationError, match="GASWISE_DATABASE_URL"):
        Settings(_env_file=None, database_url="", **settings)


async def test_snapshot_generation_preserves_v1_and_reissues_with_current_key(store):
    original = b"x" * 32
    await store.pool.execute("INSERT INTO gaswise.runtime_secrets VALUES ('snapshot-signing-v1',$1)", original)
    keys = await store.security.snapshot_keys()
    assert keys.current == original
    service = SmartService(keys, "demo", demo=CountingProvider())
    first = await service.search(SmartSearch(origin=Point(lat=34, lng=-118), calculate_routes=True))
    assert first.snapshot.key_id == "snapshot-signing-v1"
    legacy = first.snapshot.model_copy(update={"key_id": None})
    assert "key_id" not in legacy.model_dump()
    signature = hmac.digest(original, snapshot_bytes(legacy), "sha256").hex()

    rotated, concurrent = await asyncio.gather(store.security.snapshot_keys(2), store.security.snapshot_keys(2))
    assert rotated == concurrent == await store.security.snapshot_keys()
    assert rotated.current != original
    assert rotated.previous == original
    assert await store.snapshot_signing_key() == rotated.current
    for version in (1, 3, 4):
        with pytest.raises(ValueError):
            await store.security.snapshot_keys(version)
    replacement = SmartService(rotated, "demo", demo=CountingProvider())
    replacement.verify(first.snapshot, first.signature)
    result = await replacement.rerank(SmartRerank(snapshot=legacy, signature=signature, options=RankOptions()))
    assert legacy.key_id is None
    assert result.snapshot.key_id == "snapshot-signing-v2"
    assert result.snapshot.expires_at == legacy.expires_at
    replacement.verify(result.snapshot, result.signature)
    for key_id in (None, "snapshot-signing-v1", "snapshot-signing-v3"):
        with pytest.raises(InvalidSnapshotSignatureError):
            replacement.verify(result.snapshot.model_copy(update={"key_id": key_id}), result.signature)

    expired = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(InvalidSnapshotSignatureError):
        SnapshotSigner(replace(rotated, previous_until=expired)).verify(legacy, signature)
    await store.pool.execute("UPDATE gaswise.runtime_secrets SET value=$1 WHERE name='snapshot-grace-v2'",
                             expired.isoformat().encode())
    assert (await store.security.snapshot_keys()).previous is None
    next_keys = await store.security.snapshot_keys(3)
    SnapshotSigner(next_keys).verify(result.snapshot, result.signature)
    with pytest.raises(InvalidSnapshotSignatureError):
        SnapshotSigner(next_keys).verify(legacy, signature)


async def test_installation_state_is_scoped_to_the_id_and_its_token(store):
    for name in ("first", "second"):
        await store.create_alert_installation(name, name + "-token", name + "-endpoint", b"test", "UTC", "en")
    expiry = datetime.now(UTC) + timedelta(hours=1)
    for name, other in (("first", "second"), ("second", "first")):
        wrong = other + "-token"
        assert await store.alert_inbox(name, wrong) is None
        assert not await store.update_alert_need(name, wrong, "due", "high", expiry)
        assert not await store.queue_alert_test(name, wrong, "en")
        assert not await store.set_alert_watch(name, wrong, True, "id", "test", "st", "Fuel",
                                               "regular", "cash", "condition", 10, 10)
        assert not await store.disable_alert_installation(name, wrong)
        assert await store.alert_inbox(name, name + "-token") == []
        assert await store.update_alert_need(name, name + "-token", "due", "high", expiry)
    assert await store.pool.fetchval("SELECT count(*) FROM gaswise.alert_watches") == 0


async def test_production_boot_reuses_database_generation_and_fails_on_missing_key(store):
    name = await store.pool.fetchval("SELECT current_database()")
    dsn = urlsplit(os.environ["GASWISE_TEST_DATABASE_URL"])._replace(path="/" + name).geturl()
    settings = Settings(_env_file=None, environment="production", database_url=dsn, mode="demo",
                        top_tier_refresh_enabled=False, parts_http_transport="httpx",
                        vehicle_specifications_transport="httpx")
    overrides = ProviderOverrides(provider=CountingProvider(), vehicles=object())
    async with build_services(settings, overrides) as services:
        first = await services.smart.search(SmartSearch(origin=Point(lat=34, lng=-118)))
    async with build_services(settings, overrides) as services:
        services.smart.verify(first.snapshot, first.signature)
    await store.pool.execute("DELETE FROM gaswise.runtime_secrets WHERE name='snapshot-signing-v1'")
    with pytest.raises(RuntimeError, match="Missing current"):
        async with build_services(settings, overrides):
            pytest.fail("Missing active key must not be replaced on restart")
