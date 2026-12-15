import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import h3
import pytest

from gaswise.contracts.common import Point
from gaswise.contracts.sources import GasBuddySearch, GooglePriceSearch, MapsWebSearch
from gaswise.domain.pricing.acquisition_context import background_acquisition
from gaswise.infrastructure.provider_runtime.gate import SourceGate
from gaswise.services.pricing.demand_refresh import DemandQueryRefresh


class DurableCache:
    def __init__(self):
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.jobs = {}
        self.calls = []
        self.budget = {"used": 0, "background_used": 0, "background_day_used": 0}
        self.store = self

    async def observe_warm_query(self, key, source, descriptor, interval, request_cost=1):
        job = self.jobs.setdefault(key, {"key": key, "source": source, "descriptor": descriptor,
                                         "next_due": self.now + timedelta(seconds=interval)})
        job.update(last_requested_at=self.now, expires_at=self.now + timedelta(days=14), request_cost=request_cost)

    async def warming_plan(self, source):
        jobs = [j for j in self.jobs.values() if j['source'] == source and j['expires_at'] > self.now
                and j['last_requested_at'] >= self.now - timedelta(days=1)]
        return {'active': len(jobs), 'request_cost': sum(j['request_cost'] for j in jobs)}

    async def claim_warm_query(self, owner, sources):
        for job in sorted(self.jobs.values(), key=lambda row: row["next_due"]):
            if (job["source"] in sources and job["expires_at"] > self.now and job["next_due"] <= self.now
                    and job['last_requested_at'] >= self.now - timedelta(days=1) and not job.get("owner")):
                job["lease_generation"] = job.get("lease_generation", 0) + 1
                job["owner"] = owner
                return dict(job)

    async def finish_warm_query(self, key, owner, delay, error, *, generation):
        job = self.jobs[key]
        assert job["owner"] == owner and generation == job["lease_generation"]
        job.update(owner=None, next_due=self.now + timedelta(seconds=delay), error=error)
        return True

    async def budget_state(self, source):
        return self.budget

    async def get(self, source, raw_key, operation, **kwargs):
        assert background_acquisition.get()
        assert kwargs == {"wait_refresh": True}
        self.calls.append(raw_key)
        return await operation(), False


def service(cache, provider=None):
    class Provider:
        async def stations(self, query):
            assert isinstance(query, GooglePriceSearch)
            return []
    return SimpleNamespace(shared_cache=cache, gasbuddy=None, maps_web=None, waze=provider or Provider(),
                           gate=SourceGate(cache))


def raw_key(index=0):
    lat, lng = h3.cell_to_latlng(h3.latlng_to_cell(34 + index * .05, -118, 7))
    query = GooglePriceSearch(origin=Point(lat=lat, lng=lng))
    return "waze:" + query.model_dump_json()


async def test_first_observation_survives_new_scheduler_and_warms_without_renewing_demand():
    cache = DurableCache()
    first = DemandQueryRefresh(service(cache))
    await first.observe("waze", raw_key())
    job = next(iter(cache.jobs.values()))
    requested, expires = job["last_requested_at"], job["expires_at"]
    cache.now += timedelta(minutes=16)
    restarted = DemandQueryRefresh(service(cache))
    assert await restarted.step()
    assert len(cache.calls) == 1
    assert job["last_requested_at"] == requested
    assert job["expires_at"] == expires == requested + timedelta(days=14)


async def test_two_weeks_without_request_stops_warming_but_new_request_renews_retention():
    cache = DurableCache()
    warmer = DemandQueryRefresh(service(cache))
    await warmer.observe("waze", raw_key())
    cache.now += timedelta(days=13)
    await warmer.observe("waze", raw_key())
    renewed = next(iter(cache.jobs.values()))["expires_at"]
    cache.now += timedelta(days=1)
    assert await warmer.step()  # The day-13 request renewed the window.
    cache.now = renewed
    assert not await warmer.step()  # Exact expiry, even though the job is due.
    assert len(cache.calls) == 1


async def test_registration_has_no_old_twelve_query_cap_and_background_never_renews():
    cache = DurableCache()
    warmer = DemandQueryRefresh(service(cache))
    for index in range(20):
        await warmer.observe("waze", raw_key(index))
    assert len(cache.jobs) == 20
    original = next(iter(cache.jobs.values()))["last_requested_at"]
    cache.now += timedelta(days=2)
    token = background_acquisition.set(True)
    try:
        await warmer.observe("waze", raw_key())
    finally:
        background_acquisition.reset(token)
    assert next(iter(cache.jobs.values()))["last_requested_at"] == original


async def test_shared_lease_prevents_two_workers_from_loading_same_query():
    cache = DurableCache()
    started, release = asyncio.Event(), asyncio.Event()

    class SlowProvider:
        async def stations(self, query):
            started.set()
            await release.wait()
            return []

    first, second = DemandQueryRefresh(service(cache, SlowProvider())), DemandQueryRefresh(service(cache))
    await first.observe("waze", raw_key())
    cache.now += timedelta(minutes=16)
    task = asyncio.create_task(first.step())
    await started.wait()
    assert not await second.step()
    release.set()
    assert await task
    assert len(cache.calls) == 1


async def test_exhausted_budget_never_claims_a_job_or_loads_provider():
    cache = DurableCache()
    warmer = DemandQueryRefresh(service(cache))
    await warmer.observe("waze", raw_key())
    cache.now += timedelta(minutes=16)
    cache.budget["background_day_used"] = 100
    assert not await warmer.step()
    assert cache.calls == []
    assert not next(iter(cache.jobs.values())).get("owner")


async def test_failures_back_off_without_extending_retention_or_storing_transport_details():
    cache = DurableCache()

    class BrokenProvider:
        async def stations(self, query):
            raise RuntimeError("private transport diagnostics")

    warmer = DemandQueryRefresh(service(cache, BrokenProvider()))
    await warmer.observe("waze", raw_key())
    job = next(iter(cache.jobs.values()))
    expires = job["expires_at"]
    cache.now += timedelta(minutes=16)
    assert await warmer.step()
    assert job["error"] == "unclassified"
    assert job["expires_at"] == expires
    assert job["next_due"] > cache.now


async def test_shutdown_releases_the_durable_lease_without_renewing_demand():
    cache = DurableCache()
    started = asyncio.Event()

    class SlowProvider:
        async def stations(self, query):
            started.set()
            await asyncio.Event().wait()

    warmer = DemandQueryRefresh(service(cache, SlowProvider()))
    await warmer.observe("waze", raw_key())
    job = next(iter(cache.jobs.values()))
    expires = job["expires_at"]
    cache.now += timedelta(minutes=16)
    task = asyncio.create_task(warmer.step())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert job["owner"] is None
    assert job["error"] == "service_shutdown"
    assert job["expires_at"] == expires


async def test_registration_cannot_persist_routes_or_visitor_fields():
    cache = DurableCache()
    warmer = DemandQueryRefresh(service(cache))
    with pytest.raises(ValueError):
        await warmer.observe("waze", 'waze:{"origin":{"lat":34,"lng":-118},"vehicle_id":123}')
    assert not cache.jobs


async def test_versioned_waze_query_warms_all_grades_after_restart():
    from tests.pricing.test_waze_acquisition import AllFuels

    cache = DurableCache()
    provider = AllFuels()
    first = DemandQueryRefresh(service(cache, provider))
    key = 'waze:all-fuels-v1:' + raw_key().split(':', 1)[1]
    await first.observe('waze', key)
    assert json.loads(next(iter(cache.jobs.values()))['descriptor'])['all_fuels'] is True
    cache.now += timedelta(minutes=16)
    captured = []
    original_get = cache.get
    async def get(*args, **kwargs):
        rows, hit = await original_get(*args, **kwargs)
        captured.extend(rows)
        return rows, hit
    cache.get = get
    restarted = DemandQueryRefresh(service(cache, provider))
    assert await restarted.step()
    assert cache.calls == [key]
    assert provider.calls == 1
    assert {r.fuel_type for r in captured} == {'regular', 'premium'}
    assert next(iter(cache.jobs.values()))['error'] is None


async def test_warming_cost_sets_durable_interval_without_renewing_demand():
    cache = DurableCache()
    warmer = DemandQueryRefresh(service(cache))
    for index in range(8):
        await warmer.observe('waze', raw_key(index))
    cache.now += timedelta(minutes=16)
    assert await warmer.step()
    completed = next(j for j in cache.jobs.values() if j.get('error') is None and j.get('owner') is None
                     and j['next_due'] > cache.now)
    assert completed['next_due'] - cache.now == timedelta(seconds=103680)
    assert completed['last_requested_at'] < cache.now


async def test_optional_daily_share_defers_before_claiming():
    cache = DurableCache()
    warmer = DemandQueryRefresh(service(cache))
    await warmer.observe('waze', raw_key())
    cache.now += timedelta(minutes=16)
    cache.budget['background_usage'] = {'demand': 19, 'revalidation': 1}
    assert not await warmer.step()
    assert cache.calls == []


async def test_budget_deferral_is_not_source_failure_and_releases_warm_lease():
    from gaswise.domain.ports import ProviderError
    cache = DurableCache()
    class Deferred:
        async def stations(self, query):
            raise ProviderError('waze_optional_daily_budget_exhausted')
    warmer = DemandQueryRefresh(service(cache, Deferred()))
    await warmer.observe('waze', raw_key())
    cache.now += timedelta(minutes=16)
    assert not await warmer.step()
    job = next(iter(cache.jobs.values()))
    assert job['owner'] is None and job['error'] == 'source_budget_deferred'
    assert warmer.paces['waze'].errors == 0


async def test_retained_old_demand_is_dormant_until_a_new_foreground_request():
    cache = DurableCache()
    warmer = DemandQueryRefresh(service(cache))
    await warmer.observe('waze', raw_key())
    cache.now += timedelta(days=2)
    assert not await warmer.step()
    assert len(cache.jobs) == 1
    assert (await cache.warming_plan('waze'))['active'] == 0
    await warmer.observe('waze', raw_key())
    assert await warmer.step()


@pytest.mark.parametrize("source,cost", [("gasbuddy", 5), ("maps", 4), ("waze", 3)])
async def test_public_demand_only_persists_a_cell_and_rebuilds_the_foreground_key(source, cost, caplog):
    from gaswise.services.pricing.discovery import shared_viewport

    origin = Point(lat=34.0246123, lng=-118.1863219)
    center, radius = shared_viewport(origin, 5123)
    public_cell = h3.latlng_to_cell(origin.lat, origin.lng, 7)
    assert (center.lat, center.lng) == h3.cell_to_latlng(public_cell)
    query = {
        "gasbuddy": GasBuddySearch(
            origin=center, radius_meters=radius, max_pages=4, max_results=100,
            payment_type="cash_or_credit", include_payment_variants=True,
        ),
        "maps": MapsWebSearch(origin=center, radius_meters=radius, detail_limit=3),
        "waze": GooglePriceSearch(origin=center, radius_meters=radius),
    }[source]
    prefix = "waze:all-fuels-v1:" if source == "waze" else source + ":"
    foreground_key = prefix + query.model_dump_json()
    cache = DurableCache()
    seen = []

    class Provider:
        async def prices(self, rebuilt):
            seen.append(rebuilt)
            return []

        async def stations(self, rebuilt, *, all_fuels):
            assert all_fuels
            return await self.prices(rebuilt)

    svc = service(cache, Provider())
    svc.gasbuddy = svc.maps_web = svc.waze
    await DemandQueryRefresh(svc).observe(source, foreground_key)
    key, job = next(iter(cache.jobs.items()))
    assert key == hashlib.sha256(("pricing-v1:" + foreground_key).encode()).hexdigest()
    assert job["request_cost"] == cost
    assert json.loads(job["descriptor"])["cell"] == public_cell
    cache.now += timedelta(minutes=16)
    assert await DemandQueryRefresh(svc).step()
    assert seen == [query]
    assert cache.calls == [foreground_key]
    for forbidden in ("origin", "destination", "search_text", "raw_key", origin.lat, origin.lng, center.lat, center.lng):
        assert str(forbidden) not in repr(job) + caplog.text


async def test_private_and_fine_grained_queries_do_not_create_jobs_or_reach_logs(caplog):
    cache = DurableCache()
    worker = DemandQueryRefresh(service(cache))
    point = Point(lat=34.0246123, lng=-118.1863219)
    lat, lng = h3.cell_to_latlng(h3.latlng_to_cell(point.lat, point.lng, 7))
    center = Point(lat=lat, lng=lng)
    tile_lat, tile_lng = h3.cell_to_latlng(h3.latlng_to_cell(point.lat, point.lng, 8))
    for source, request in [
        ("maps", MapsWebSearch(origin=point)),
        ("maps", MapsWebSearch(origin=center, search_text="123 Private Street")),
        ("maps", MapsWebSearch(origin=Point(lat=tile_lat, lng=tile_lng))),
        ("gasbuddy", GasBuddySearch(origin=center, postal_code="90210", radius_meters=5000)),
        ("waze", GooglePriceSearch(origin=point, radius_meters=50000)),
    ]:
        await worker.observe(source, source + ":" + request.model_dump_json())
    with pytest.raises(ValueError, match="^Invalid public demand query$"):
        await worker.observe("waze", raw_key()[:-1] + ',"destination":{"lat":34.189675,"lng":-118.43671}}')
    assert not cache.jobs
    for forbidden in ("123 Private Street", "90210", "34.189675", "-118.43671", str(point.lat), str(point.lng)):
        assert forbidden not in caplog.text


async def test_tampered_cell_cannot_overwrite_the_original_cache_entry():
    cache = DurableCache()
    worker = DemandQueryRefresh(service(cache))
    await worker.observe("waze", raw_key())
    job = next(iter(cache.jobs.values()))
    data = json.loads(job["descriptor"])
    data["cell"] = h3.latlng_to_cell(35, -118, 7)
    job["descriptor"] = json.dumps(data)
    cache.now += timedelta(minutes=16)
    assert await worker.step()
    assert job["error"] and job["owner"] is None
    assert not cache.calls


@pytest.mark.parametrize("failure", [False, True])
async def test_rejected_generation_cannot_change_worker_pacing(failure):
    class ReclaimedCache(DurableCache):
        async def finish_warm_query(self, key, owner, delay, error, *, generation):
            assert generation == 1
            return False

    class Provider:
        async def stations(self, query):
            if failure:
                raise RuntimeError("provider unavailable")
            return []

    cache = ReclaimedCache()
    worker = DemandQueryRefresh(service(cache, Provider()))
    await worker.observe("waze", raw_key())
    cache.now += timedelta(minutes=16)
    pace = worker.paces["waze"]
    pace.failures = 1
    assert not await worker.step()
    assert (pace.not_before, pace.failures, pace.errors) == (0, 1, 0)
