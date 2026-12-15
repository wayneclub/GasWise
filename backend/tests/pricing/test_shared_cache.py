import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from gaswise.domain.ports import ProviderError
from gaswise.domain.pricing.cache_port import CachedQuery
from gaswise.services.pricing.shared_cache import SharedPricingCache


class Store:
    def __init__(self):
        self.entries, self.owners = {}, {}
    async def read(self,key):
        return self.entries.get(key)
    async def claim(self,key,source,owner):
        if key in self.owners:
            return False
        self.owners[key] = owner
        return True
    async def save(self,key,source,owner,payload,fresh_seconds):
        assert self.owners[key] == owner
        self.entries[key] = CachedQuery(payload,True,True,datetime.now(UTC))
        return self.entries[key].fetched_at
    async def fail(self,key,owner,reason):
        record = self.entries.get(key)
        if record:
            record.failure = reason
        else:
            self.entries[key] = CachedQuery(None,False,False,None,failure=reason)
    async def renew(self,key,owner):
        return self.owners.get(key) == owner
    async def release(self,key,owner):
        if self.owners.get(key) == owner:
            self.owners.pop(key)


async def test_stale_cache_returns_without_waiting_for_refresh_and_coalesces_across_instances():
    store = Store()
    one, two = SharedPricingCache(store), SharedPricingCache(store)
    calls, release = [], asyncio.Event()
    async def load():
        calls.append(1)
        return []
    assert await one.get("waze","same-public-cell",load) == ([],False)
    assert await two.get("waze","same-public-cell",load) == ([],True)
    assert len(calls) == 1
    next(iter(store.entries.values())).fresh = False
    refresh_started = asyncio.Event()
    async def refresh():
        refresh_started.set()
        calls.append(1)
        await release.wait()
        return []
    assert await one.get("waze","same-public-cell",refresh) == ([],True)
    assert await two.get("waze","same-public-cell",refresh) == ([],True)
    await asyncio.wait_for(refresh_started.wait(),1)
    assert len(calls) == 2
    release.set()
    await asyncio.gather(*one.tasks)
    assert await two.get("waze","same-public-cell",refresh) == ([],True)
    assert not store.owners
    await one.close()
    await two.close()


async def test_database_read_failure_never_falls_back_to_repeated_source_fetches():
    class Broken(Store):
        async def read(self,key):
            raise RuntimeError("private DB diagnostics")
    async def source():
        pytest.fail("Upstream must not be called when the shared cache cannot be consulted")
    with pytest.raises(ProviderError,match="shared_pricing_cache_unavailable"):
        await SharedPricingCache(Broken()).get("waze","public-cell",source)


async def test_fixed_collection_waits_for_stale_refresh_before_completion():
    store = Store()
    cache = SharedPricingCache(store)
    async def initial():
        return []
    await cache.get("waze", "fixed-base", initial)
    next(iter(store.entries.values())).fresh = False
    started, release = asyncio.Event(), asyncio.Event()
    async def refresh():
        started.set()
        await release.wait()
        return []
    task = asyncio.create_task(cache.get("waze", "fixed-base", refresh, wait_refresh=True))
    await asyncio.wait_for(started.wait(), 1)
    assert not task.done()
    assert not cache.tasks  # Synchronous completion, not stale-while-revalidate.
    release.set()
    assert await task == ([], False)
    assert next(iter(store.entries.values())).fresh
    await cache.close()


async def test_stale_foreground_read_refresh_uses_background_budget_and_restores_context():
    from gaswise.domain.pricing.acquisition_context import background_acquisition, mandatory_acquisition
    from gaswise.providers.storage.request_budget import RequestBudget

    class BudgetStore:
        calls = []

        async def consume(self, source, limit, **options):
            self.calls.append((source, options))

    store = Store()
    budget_store = BudgetStore()
    budget = RequestBudget(budget_store, {'waze': 20})
    cache = SharedPricingCache(store)
    async def load():
        await budget.before('waze')
        return []
    assert not background_acquisition.get()
    await cache.get('waze', 'stale-context', load)
    next(iter(store.entries.values())).fresh = False
    token = mandatory_acquisition.set(True)
    try:
        _, hit = await cache.get('waze', 'stale-context', load)
        assert hit
        await asyncio.gather(*cache.tasks)
        assert mandatory_acquisition.get()
    finally:
        mandatory_acquisition.reset(token)
    assert budget_store.calls == [('waze', {}), ('waze', {'background': True, 'background_daily_limit': 100, 'purpose': 'revalidation'})]
    assert not background_acquisition.get()
    assert not store.owners
    await cache.close()


async def test_stale_background_budget_exhaustion_keeps_cached_result_and_skips_http():
    from gaswise.providers.storage.request_budget import RequestBudget

    class ExhaustedBudget:
        async def consume(self, source, limit, **options):
            if options.get('background'):
                raise ProviderError('waze_background_daily_budget_exhausted')

    store = Store()
    cache = SharedPricingCache(store)
    budget = RequestBudget(ExhaustedBudget(), {'waze': 20})
    requests = []
    async def load():
        await budget.before('waze')
        requests.append(1)
        return []
    await cache.get('waze', 'exhausted-stale', load)
    next(iter(store.entries.values())).fresh = False
    assert await cache.get('waze', 'exhausted-stale', load) == ([], True)
    await asyncio.gather(*cache.tasks)
    assert requests == [1]
    assert not store.owners
    assert not next(iter(store.entries.values())).fresh
    await cache.close()


async def test_lost_save_lease_is_not_reported_as_success_or_fresh_data():
    class LostLease(Store):
        async def save(self, *args):
            return None
    store = LostLease()
    cache = SharedPricingCache(store)
    async def load():
        return []
    with pytest.raises(ProviderError, match='shared_pricing_refresh_lease_lost'):
        await cache.get('waze', 'lost-save', load, wait_refresh=True)
    assert not store.owners
    await cache.close()


async def test_failed_owner_does_not_make_other_sources_wait_for_a_result_that_will_not_arrive():
    class FailedStore(Store):
        cooldown = False

        async def claim(self, *args):
            if self.cooldown:
                return False
            return await super().claim(*args)

        async def release(self, *args):
            self.cooldown = True
            await super().release(*args)

        async def fail(self, key, owner, reason):
            self.entries[key] = CachedQuery([], False, False, None, failure=reason)

    store = FailedStore()
    cache = SharedPricingCache(store)
    calls = []
    async def broken():
        calls.append(1)
        raise ProviderError('waze_reauthentication_required')
    with pytest.raises(ProviderError, match='waze_reauthentication_required'):
        await cache.get('waze', 'auth-failure', broken)
    with pytest.raises(ProviderError, match='waze_reauthentication_required') as caught:
        await asyncio.wait_for(cache.get('waze', 'auth-failure', broken), .2)
    assert caught.value.cache_hit
    assert calls == [1]
    await cache.close()


async def test_collection_report_forwards_window_and_preserves_public_errors():
    now = datetime.now(UTC)
    window = (now - timedelta(hours=24), now)
    public_error = ProviderError("shared_pricing_refresh_pending")

    class ReportStore:
        async def collection_report(self, start, end):
            if start == end:
                raise public_error
            return {"start": start, "end": end}

    cache = SharedPricingCache(ReportStore())
    assert await cache.collection_report(*window) == {"start": window[0], "end": window[1]}
    with pytest.raises(ProviderError) as caught:
        await cache.collection_report(now, now)
    assert caught.value is public_error


async def test_optional_refresh_burst_is_bounded_and_shutdown_releases_claims():
    store = Store()
    cache = SharedPricingCache(store)
    started = asyncio.Queue()

    async def refresh():
        await started.put(True)
        await asyncio.Event().wait()

    async def initial():
        return []

    keys = [str(index) for index in range(cache.refresh_capacity + 5)]
    for key in keys:
        await cache.get("waze", key, initial)
    for record in store.entries.values():
        record.fresh = False
    async with asyncio.timeout(2):
        await asyncio.gather(*(cache.get("waze", key, refresh) for key in keys * 2))
        for _ in range(cache.refresh_capacity):
            await started.get()
        assert len(cache.tasks) == len(store.owners) == cache.refresh_capacity
        await cache.close()
    assert not cache.tasks and not cache.refreshing and not store.owners


async def test_shutdown_before_optional_refresh_starts_does_not_claim_a_lease():
    store = Store()
    cache = SharedPricingCache(store)

    async def initial():
        return []

    await cache.get("waze", "key", initial)
    next(iter(store.entries.values())).fresh = False
    await cache.get("waze", "key", initial)
    await cache.close()
    assert not store.owners and not cache.refreshing


async def test_refresh_does_not_overwrite_original_search_cache_observations():
    from gaswise.services.pricing.shared_cache import cache_observations

    store = Store()
    cache = SharedPricingCache(store)

    async def load():
        return []

    await cache.get("waze", "key", load)
    next(iter(store.entries.values())).fresh = False
    observations = {}
    token = cache_observations.set(observations)
    try:
        await cache.get("waze", "key", load)
        await asyncio.gather(*cache.tasks)
        assert observations["waze"]["state"] == "stale"
        assert next(iter(store.entries.values())).fresh
    finally:
        cache_observations.reset(token)
        await cache.close()
