"""Cross-process reuse and demand-driven refresh of public provider observations."""

import asyncio
import hashlib
import logging
import uuid
from contextvars import Context, ContextVar
from datetime import datetime
from time import monotonic

from pydantic import TypeAdapter

from gaswise.contracts.common import Station
from gaswise.contracts.sources import GasBuddyPrices, MapsWebPrices
from gaswise.domain.ports import ProviderError
from gaswise.domain.pricing.acquisition_context import (
    acquisition,
)
from gaswise.domain.pricing.cache_policy import prune_quotes
from gaswise.domain.pricing.cache_port import PricingCacheStore
from gaswise.domain.pricing.collection_errors import safe_failure_code
from gaswise.infrastructure.observability import cache_event, current, job, measure, provider_call
from gaswise.infrastructure.workload import background, defer_checkout
from gaswise.services.pricing.quote_projection import QuoteReader
from gaswise.shared.store import store_call as store_call

CODECS = {"gasbuddy": GasBuddyPrices, "maps": MapsWebPrices, "waze": TypeAdapter(list[Station])}
logger = logging.getLogger(__name__)
cache_observations = ContextVar("pricing_cache_observations", default=None)


def record_check(source, fetched_at, state):
    observations = cache_observations.get()
    if observations is None or fetched_at is None:
        return
    previous = observations.get(source)
    observations[source] = {
        "checked_at": min(previous["checked_at"], fetched_at) if previous else fetched_at,
        "state": "stale" if state == "stale" or previous and previous["state"] == "stale" else "fresh",
    }


class SharedPricingCache:
    def __init__(self, store: PricingCacheStore, fresh_seconds=900, *,
                 quote_reader: QuoteReader | None = None, shadow=False):
        self.quote_reader = quote_reader
        self.shadow = shadow
        self.store, self.fresh_seconds = store, fresh_seconds
        self.tasks = set()
        self.refreshing = set()
        self.refresh_capacity = 8
        self.closed = False

    async def nearby_inventory(self, origin, radius):
        return await store_call(self.store.nearby_inventory(origin, radius))

    async def price_history(self, canonical_id, source, station_id, fuel_type, days):
        if not hasattr(self.store, "price_history"):
            raise ProviderError("price_history_unavailable")
        return await store_call(self.store.price_history(canonical_id, source, station_id, fuel_type, days))

    async def payment_history(self, stations):
        if not hasattr(self.store, "payment_history"):
            return {}
        ids = list({s.canonical_id for s in stations if s.canonical_id})
        fuels = list({s.fuel_type for s in stations})
        return await store_call(self.store.payment_history(ids, fuels))

    async def collection_report(self, start: datetime, end: datetime) -> dict:
        return await store_call(self.store.collection_report(start, end))

    def decode(self, source, payload, stale=False):
        codec = CODECS[source]
        if source == "waze":
            return codec.validate_python(prune_quotes(payload))
        result = codec.model_validate(prune_quotes(payload))
        if stale:
            result.warnings.append("Cached source data is older than the refresh window; background refresh is subject to source limits. Original report times are unchanged.")
        return result

    async def get(self, source, raw_key, operation, *, wait_refresh=False):
        # Versioned adapter/query keys exclude visitors, sessions, vehicle options and routes.
        key = hashlib.sha256(("pricing-v1:" + raw_key).encode()).hexdigest()
        record = await store_call(self.store.read(key))
        if record and record.fresh:
            cache_event("hit")
            record_check(source, record.fetched_at, "fresh")
            return self.decode(source, record.payload), True
        if record and record.failure and (wait_refresh or not record.usable):
            cache_event("hit")
            error = ProviderError(record.failure)
            error.cache_hit, error.upstream_http_requests = True, 0
            raise error
        if record and record.usable and not wait_refresh:
            cache_event("stale")
            record_check(source, record.fetched_at, "stale")
            # Optional work has no unbounded queue. Claim inside the task so
            # shutdown before its first instruction cannot strand a DB lease.
            if not self.closed and key not in self.refreshing and len(self.refreshing) < self.refresh_capacity:
                self.refreshing.add(key)
                task = asyncio.create_task(self._background(source, key, operation), context=Context())
                self.tasks.add(task)

                def finished(done):
                    self.tasks.discard(done)
                    self.refreshing.discard(key)

                task.add_done_callback(finished)
            return self.decode(source, record.payload, stale=True), True
        cache_event("miss")
        owner = uuid.uuid4().hex
        if await store_call(self.store.claim(key, source, owner)):
            return await self._load(source, key, owner, operation)
        # Another process is loading a cold query. Wait for its DB result, never duplicate I/O.
        deadline = monotonic() + 20
        while monotonic() < deadline:
            await asyncio.sleep(.1)
            record = await store_call(self.store.read(key))
            if record and record.failure and not record.usable:
                error = ProviderError(record.failure)
                error.cache_hit, error.upstream_http_requests = True, 0
                raise error
            if record and record.usable:
                record_check(source, record.fetched_at, "fresh" if record.fresh else "stale")
                return self.decode(source, record.payload), True
        raise ProviderError("shared_pricing_refresh_pending")

    async def _load(self, source, key, owner, operation):
        heartbeat = None
        try:
            # Recheck after claiming: another worker may have just completed a refresh.
            record = await store_call(self.store.read(key))
            if record and record.fresh:
                record_check(source, record.fetched_at, "fresh")
                return self.decode(source, record.payload), True
            provider_call()
            operation_task = asyncio.create_task(operation())
            lease_errors = []
            heartbeat = asyncio.create_task(self._keep_lease(key, owner, operation_task, lease_errors))
            try:
                value = await operation_task
            except asyncio.CancelledError:
                if lease_errors:
                    raise lease_errors[0] from None
                raise
            payload = (
                [station.model_dump(mode="json") for station in value]
                if source == "waze" else value.model_dump(mode="json")
            )
            # A search may have arrived during upstream I/O. Yield before
            # starting the ingestion transaction, never while holding locks.
            if background.get():
                defer_checkout.set(True)
            checked_at = await store_call(self.store.save(key, source, owner, payload, self.fresh_seconds))
            if checked_at is None:
                raise ProviderError("shared_pricing_refresh_lease_lost")
            record_check(source, checked_at, "fresh")
            return self.decode(source, payload), False
        except Exception as error:
            reason = safe_failure_code(error)
            if reason == "unclassified":
                reason = "shared_pricing_refresh_pending"
            await store_call(self.store.fail(key, owner, reason))
            raise
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
            await store_call(self.store.release(key, owner))

    async def _keep_lease(self, key, owner, operation_task, errors):
        while not operation_task.done():
            await asyncio.sleep(30)
            try:
                if not await store_call(self.store.renew(key, owner)):
                    raise ProviderError("shared_pricing_refresh_lease_lost")
            except ProviderError as error:
                errors.append(error)
                operation_task.cancel()
                return

    @job("refresh")
    async def _background(self, source, key, operation):
        # A fresh context isolates mutable request observations. Revalidation
        # must not consume foreground or reserved allowance.
        with acquisition(background=True, mandatory=False, purpose="revalidation"):
            try:
                owner = uuid.uuid4().hex
                if await store_call(self.store.claim(key, source, owner)):
                    async with asyncio.timeout(180):
                        await self._load(source, key, owner, operation)
            except Exception as exc:
                if metrics := current.get():
                    metrics.failed(exc)
                # Log no URLs, DSNs, cookies, payloads or caller coordinates.
                logger.warning("Shared public pricing refresh deferred for %s", source)

    async def budget_state(self, source):
        return await store_call(self.store.budget_state(source))

    async def observe(self, stations):
        await store_call(self.store.observe(stations))

    async def mappings(self, source, ids):
        return await store_call(self.store.mappings(source, ids))

    async def maintain(self):
        while not self.closed:
            try:
                with measure("maintenance"):
                    await store_call(self.store.cleanup())
            except ProviderError:
                logger.warning("Shared pricing cleanup unavailable")
            await asyncio.sleep(3600)

    async def close(self):
        self.closed = True
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
