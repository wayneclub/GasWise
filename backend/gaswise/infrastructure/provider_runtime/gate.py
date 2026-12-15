"""Per-source admission for upstream calls: response cache, request coalescing,
concurrency slots, failure memory and circuit breakers. Knows nothing about pricing."""

import asyncio
import copy
import hashlib
from collections.abc import Awaitable, Callable

from gaswise.infrastructure.observability import cache_event, provider_call
from gaswise.shared.errors import ProviderError, ProviderUnavailableError

from .cache import TTLCache
from .circuit_breaker import CircuitBreakerRegistry
from .context import acquisition, acquisition_purpose, background_acquisition
from .execution import ProviderExecution

SHARED_SOURCES = frozenset({"gasbuddy", "maps", "waze"})


class SourceGate(ProviderExecution):
    def __init__(self, shared_cache=None):
        self.shared_cache = shared_cache
        # Optional demand observer for background refresh of popular queries.
        self.demand_refresh = None
        self.inflight = {}
        self.waiters = {}
        # Maps discovery runs one whole-area request and then waves of nearest
        # unproven points. Measured production first searches spent ~4.5s in four
        # sequential six-wide waves; the wave width and slot count must agree or
        # the extra tiles simply queue. Per-source minute budgets still apply.
        self.source_slots = {"gasbuddy": asyncio.Semaphore(1), "maps": asyncio.Semaphore(8), "waze": asyncio.Semaphore(2), "aaa": asyncio.Semaphore(1)}
        self.background_gasbuddy_slot = asyncio.Semaphore(1)
        # Background work also takes a shared source slot. Limit it before
        # joining that queue so searches retain six Maps slots and one Waze slot.
        self.background_slots = {"maps": asyncio.Semaphore(2), "waze": asyncio.Semaphore(1)}
        # Each station route is two dependent website requests. A live 20-route
        # search took ~5.3s at four slots; eight keeps the same bounded shortlist
        # but halves the number of waves. Routes are cached for 300s.
        self.route_slots = asyncio.Semaphore(8)
        self.cache = TTLCache()
        self.failures = TTLCache(capacity=64)
        self.source_failures = TTLCache(capacity=16)
        self.circuit_breakers = CircuitBreakerRegistry(failure_threshold=3, recovery_timeout=30.0)

    async def execute[T](self, source: str, purpose: str, call: Callable[[], Awaitable[T]]) -> T:
        """Acquire at execution time so a stale refresh uses its own background context."""
        slot = self.source_slots.get(source)
        if source == "gasbuddy" and background_acquisition.get() and self.shared_cache is not None:
            slot = self.background_gasbuddy_slot
        with acquisition(purpose=purpose):
            if slot is None:
                return await call()
            limit = self.background_slots.get(source) if background_acquisition.get() else None
            if limit is not None:
                async with limit, slot:
                    return await call()
            async with slot:
                return await call()

    async def cached(self, key, operation, seconds=90, refresh=False):
        source = key.split(":", 1)[0]
        if self.shared_cache is not None and source in SHARED_SOURCES:
            # Forced refresh cannot bypass the cross-user freshness window or source budgets.
            async def shared_operation():
                return await self.execute(source, acquisition_purpose.get(), operation)

            if self.demand_refresh is not None:
                await self.demand_refresh.observe(source, key)
            return await self.shared_cache.get(source, key, shared_operation)
        # Keys are digests: exact origin/query identity without plaintext coordinates.
        key = "cache:" + hashlib.sha256(key.encode()).hexdigest()
        if not refresh:
            failure = self.failures.get(key)
            if failure is not None:
                error = ProviderError(failure)
                error.cache_hit, error.upstream_http_requests = True, 0
                raise error
            value = self.cache.get(key)
            if value is not None:
                cache_event("hit")
                return value, True
        shared = key in self.inflight
        cache_event("hit" if shared else "miss")

        async def guarded_operation():
            if not self.circuit_breakers.can_execute(source):
                breaker = self.circuit_breakers.get(source)
                error_msg = breaker.last_error or f"{source}_circuit_open"
                error = ProviderUnavailableError(error_msg)
                error.cache_hit = True
                raise error
            failure = self.source_failures.get(source)
            if failure:
                error = ProviderError(failure)
                error.cache_hit = True
                raise error
            provider_call()
            return await operation()

        async def load():
            try:
                value = await self.execute(source, acquisition_purpose.get(), guarded_operation)
            except ProviderError as error:
                self.circuit_breakers.record_failure(source, error)
                if error.is_rate_limited:
                    self.source_failures.put(source, str(error), 30)
                self.failures.put(key, str(error), 30)
                raise
            self.circuit_breakers.record_success(source)
            self.failures.entries.pop(key, None)
            self.cache.put(key, value, seconds)
            return value

        try:
            value = await self.coalesce(key, load)
        except ProviderError as error:
            owned = copy.copy(error)
            owned.cache_hit = shared or getattr(error, "cache_hit", False)
            if shared:
                owned.upstream_http_requests = 0
            raise owned from None
        return copy.deepcopy(value), shared

    async def coalesce(self, key, operation):
        # Merge concurrent clicks; no retained completed-response cache.
        task = self.inflight.get(key)
        if task is None:
            task = asyncio.create_task(operation())
            self.inflight[key] = task

            def cleanup(done):
                if self.inflight.get(key) is done:
                    self.inflight.pop(key, None)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(cleanup)
        self.waiters[key] = self.waiters.get(key, 0) + 1
        try:
            return await asyncio.shield(task)
        finally:
            self.waiters[key] -= 1
            if self.waiters[key] == 0:
                self.waiters.pop(key)
                if not task.done():
                    task.cancel()
            if task.done() and self.inflight.get(key) is task:
                self.inflight.pop(key, None)

    async def close(self):
        self.circuit_breakers.clear()
        if self.shared_cache is not None:
            await self.shared_cache.close()
        tasks = list(self.inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.inflight.clear()
        self.cache.clear()
        self.failures.clear()
        self.source_failures.clear()
