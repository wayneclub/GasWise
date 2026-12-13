"""Bounded cached acquisition and signed client-held snapshots; no persistent history."""

import asyncio
import copy
import hashlib
import hmac
import json
import math
import secrets
from datetime import UTC, datetime, timedelta
from time import monotonic, perf_counter

from gaswise.contracts.common import Route
from gaswise.contracts.search import Search
from gaswise.contracts.smart import (
    ProgressiveSearchState,
    SmartResult,
    SmartSearch,
    SmartSnapshot,
    SnapshotRoute,
)
from gaswise.domain.ports import (
    InvalidSnapshotSignatureError,
    PriceSnapshot,
    ProgressiveSearchCapacityExceeded,
    ProviderError,
    ProviderUnavailableError,
    SmartRoutingNotConfiguredError,
    SnapshotExpiredError,
    SnapshotNoRoutesError,
    VehicleCatalogNotConfiguredError,
)
from gaswise.domain.pricing.comparison import (
    comparison_price,
    distance_meters,
    select_prices,
)
from gaswise.domain.pricing.payment import snapshot_history
from gaswise.domain.pricing.route_estimates import estimate_route
from gaswise.domain.pricing.shared_cache import background_acquisition
from gaswise.domain.pricing.top_tier import tag_top_tier
from gaswise.domain.vehicles.fuel_policy import check_vehicle_fuel, resolve_fuel_query
from gaswise.services.pricing.cache import TTLCache
from gaswise.services.pricing.circuit_breaker import CircuitBreakerRegistry
from gaswise.services.pricing.discovery import acquire
from gaswise.services.pricing.progressive import ProgressiveSearchManager
from gaswise.services.pricing.regional import address_region, benchmarks, match_benchmark
from gaswise.services.pricing.search import SearchService
from gaswise.services.pricing.shared_cache import cache_observations
from gaswise.services.pricing.source_merge import Collection, merge_sources
from gaswise.services.pricing.signer import SnapshotSigner, canonical, snapshot_bytes


def point_key(point):
    return point.lat, point.lng


class SnapshotProvider:
    def __init__(self, snapshot):
        self.data = snapshot
        self.candidate_limit = 1000 if snapshot.estimate_unrouted_routes else 30

    async def snapshot(self, query):
        return PriceSnapshot(self.data.stations, self.data.source_statuses)

    async def stations(self, query):
        return (await self.snapshot(query)).stations

    async def route(self, origin, destination, via=None):
        if via is None and self.data.baseline is not None:
            return self.data.baseline
        for row in self.data.routes:
            if via is not None and point_key(row.via) == point_key(via):
                return row.route
        if self.data.estimate_unrouted_routes and via is not None and self.data.baseline is not None:
            return estimate_route(origin, destination, via, self.data.baseline)
        raise ProviderError("route_not_in_snapshot")


class SmartService:
    def __init__(
        self,
        secret,
        mode,
        gasbuddy=None,
        google=None,
        router=None,
        demo=None,
        waze=None,
        maps_web=None,
        vehicles=None,
        top_tier=None,
        aaa=None,
        shared_cache=None,
    ):
        self.secret, self.mode = secret, mode
        self.gasbuddy, self.google, self.router, self.demo = gasbuddy, google, router, demo
        self.waze = waze
        self.maps_web = maps_web
        self.vehicles = vehicles
        self.top_tier = top_tier
        self.aaa = aaa
        self.shared_cache = shared_cache
        self.hot_refresh = None
        self.base_collection = None
        self.inflight = {}
        self.waiters = {}
        # Maps discovery runs one whole-area request and then waves of nearest
        # unproven points. Measured production first searches spent ~4.5s in four
        # sequential six-wide waves; the wave width and slot count must agree or
        # the extra tiles simply queue. Per-source minute budgets still apply.
        self.source_slots = {"gasbuddy": asyncio.Semaphore(1), "maps": asyncio.Semaphore(8), "waze": asyncio.Semaphore(2), "aaa": asyncio.Semaphore(1)}
        self.background_gasbuddy_slot = asyncio.Semaphore(1)
        # Each station route is two dependent website requests. A live 20-route
        # search took ~5.3s at four slots; eight keeps the same bounded shortlist
        # but halves the number of waves. Routes are cached for 300s.
        self.route_slots = asyncio.Semaphore(8)
        self.cache = TTLCache()
        self.failures = TTLCache(capacity=64)
        self.source_failures = TTLCache(capacity=16)
        self.circuit_breakers = CircuitBreakerRegistry(failure_threshold=3, recovery_timeout=30.0)
        self.signer = SnapshotSigner(secret)
        self.progressive = ProgressiveSearchManager(self)

    def sign(self, snapshot):
        return self.signer.sign(snapshot)

    async def search(self, query):
        return await self.coalesce("search:" + query.model_dump_json(), lambda: self.collect(query))

    async def start_progressive_search(self, query):
        return await self.progressive.start(query)

    async def poll_progressive_search(self, job_id, after_revision=None):
        return await self.progressive.poll(job_id, after_revision=after_revision)

    async def cached(self, key, operation, seconds=90, refresh=False):
        source = key.split(":", 1)[0]
        source_slot = self.source_slots.get(source)
        if self.shared_cache is not None and source in {"gasbuddy", "maps", "waze"}:
            # Forced refresh cannot bypass the cross-user freshness window or source budgets.
            async def shared_operation():
                slot = self.background_gasbuddy_slot if source == "gasbuddy" and background_acquisition.get() else source_slot
                async with slot:
                    return await operation()
            if self.hot_refresh is not None:
                await self.hot_refresh.observe(source, key, shared_operation)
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
                return value, True
        shared = key in self.inflight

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
            return await operation()

        async def load():
            try:
                if source_slot is None:
                    value = await guarded_operation()
                else:
                    async with source_slot:
                        value = await guarded_operation()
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
        await self.progressive.close()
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

    async def collect(self, query, vehicle_override=None, sources=None):
        token = cache_observations.set({})
        try:
            return await self._collect(query, vehicle_override, sources)
        finally:
            cache_observations.reset(token)

    async def _collect(self, query, vehicle_override=None, sources=None):
        started = perf_counter()
        stage_timings = {}
        if query.calculate_routes and self.router is None and self.demo is None:
            # Fail before collecting any price or Places data.
            raise SmartRoutingNotConfiguredError()
        search = Search.model_validate(
            query.model_dump(exclude={"estimate_unrouted_routes", "calculate_routes", "route_limit", "maps_detail_limit", "discovery_tiles", "force_refresh", "gasbuddy_page_limit", "station_lookup_limit"})
        )
        vehicle = vehicle_override
        if search.vehicle_id is not None and vehicle is None:
            vehicle = await self._vehicle(search.vehicle_id)
        search = resolve_fuel_query(search, vehicle)
        if vehicle is not None:
            check_vehicle_fuel(vehicle, search)
        calls = {"gasbuddy_search": 0, "google_nearby": 0, "google_text_search": 0, "routes": 0}
        if vehicle is not None:
            calls["vehicle_catalog_lookup"] = int(vehicle_override is None)
        c = Collection(search=search, calls=calls)
        if vehicle and vehicle.fuel_recommendation:
            c.warnings.extend(vehicle.fuel_recommendation.assessment_warnings)
        if self.demo is not None:
            c.stations = await self.demo.stations(search.model_copy(update={"max_results": 10}))
            c.status("synthetic", quote_count=len(c.stations))
        else:
            acquisitions = await acquire(self, search, query, stage_timings, sources)
            await merge_sources(self, acquisitions, c, query, sources)
        await self._enrich(c)
        now = datetime.now(UTC)
        snapshot = SmartSnapshot(
            query=search,
            estimate_unrouted_routes=query.estimate_unrouted_routes,
            acquisition_options={key: getattr(query, key) for key in ("gasbuddy_page_limit", "discovery_tiles", "maps_detail_limit", "station_lookup_limit")},
            stations=c.stations,
            source_statuses=c.statuses,
            source_cache=cache_observations.get() or {},
            collected_at=now,
            expires_at=now + timedelta(minutes=10),
            warnings=c.warnings,
            unlocated_gasbuddy=c.unlocated[:100],
            discovery_area_covered=c.discovery_area_covered,
            discovery_metrics=c.discovery_metrics,
            inventory=c.maps_inventory,
            vehicle=vehicle,
        )
        discovery_done = perf_counter()

        async def timed(name, operation):
            started = perf_counter()
            try:
                await operation
            finally:
                stage_timings[name] = round((perf_counter() - started) * 1000, 1)

        if query.calculate_routes:
            await asyncio.gather(
                timed("routes", self.collect_routes(snapshot, min(query.route_limit, 20) if query.estimate_unrouted_routes else query.route_limit, calls)),
                timed("aaa_averages", self._regional_averages(snapshot, c)),
            )
        else:
            await timed("aaa_averages", self._regional_averages(snapshot, c))
        routes_done = perf_counter()
        signature = self.sign(snapshot)
        ranking = await self.rank(snapshot, search) if query.calculate_routes else None
        timings_ms = {
            "discovery": round((discovery_done - started) * 1000, 1),
            "routes_and_averages": round((routes_done - discovery_done) * 1000, 1),
            "ranking": round((perf_counter() - routes_done) * 1000, 1),
            **stage_timings,
            "total": round((perf_counter() - started) * 1000, 1),
        }
        return SmartResult(snapshot=snapshot, signature=signature, ranking=ranking, cache_hits=calls.pop("_cache_hits", 0), upstream_calls=calls, timings_ms=timings_ms)

    async def _vehicle(self, vehicle_id):
        if self.vehicles is None:
            raise VehicleCatalogNotConfiguredError()
        return await self.vehicles.vehicle(vehicle_id)

    async def _enrich(self, c):
        if self.top_tier is not None:
            # Tagged once at acquisition and signed with the snapshot; reranks reuse the tags.
            c.stations = tag_top_tier(c.stations, self.top_tier.index)
        if self.shared_cache is None:
            return
        await self.shared_cache.observe(c.stations)
        if not hasattr(self.shared_cache, "payment_history"):
            return
        try:
            history = await self.shared_cache.payment_history(c.stations)
        except ProviderError:
            c.warnings.append("Station payment history unavailable; no history estimate used.")
            return
        c.stations = [
            s.model_copy(update={"payment_history": snapshot_history(s, history.get(s.canonical_id, [])) if s.payment_type == "unknown" else []})
            for s in c.stations
        ]

    async def _regional_averages(self, snapshot, c):
        if self.aaa is None:
            return
        states = sorted({state for st in c.stations if (state := address_region(st.address)[1])})[:3]
        for state in states:
            try:
                data, hit = await self.cached("aaa:" + state, lambda state=state: self.aaa.averages(state), seconds=21600)
            except ProviderError as error:
                c.count_error("aaa_averages", error)
                snapshot.warnings.append("AAA regional average unavailable for " + state)
                continue
            c.count("aaa_averages", hit)
            snapshot.regional_averages.extend(benchmarks(data, c.search.fuel_type))

    async def collect_routes(self, snapshot, route_limit, calls):
        search = snapshot.query
        now = datetime.now(UTC)
        snapshot.routes_checked_at = snapshot.routes_checked_at or now
        router = self.demo or self.router
        counter_name = getattr(router, "http_counter_name", None)
        if counter_name:
            calls[counter_name] = 0
        destination = search.destination if search.trip_mode == "on_route" else search.origin

        async def fetch_route(via=None):
            try:
                route, hit = await self.cached(
                    "route:" + json.dumps([point_key(search.origin), point_key(destination), point_key(via) if via else None]),
                    lambda: router.route(search.origin, destination, via), seconds=300,
                )
                calls["routes"] -= int(hit and self.demo is None)
                calls["_cache_hits"] = calls.get("_cache_hits", 0) + int(hit)
            except ProviderError as error:
                cached_failure = getattr(error, "cache_hit", False)
                calls["routes"] -= int(cached_failure and self.demo is None)
                calls["_cache_hits"] = calls.get("_cache_hits", 0) + int(cached_failure)
                if counter_name:
                    calls[counter_name] += getattr(error, "upstream_http_requests", 0)
                raise
            if counter_name:
                calls[counter_name] += route.upstream_http_requests if not hit else 0
            return route

        if search.trip_mode == "on_route" and snapshot.baseline is None:
            calls["routes"] += int(self.demo is None)
            snapshot.baseline = await fetch_route()
        elif snapshot.baseline is None:
            snapshot.baseline = Route(distance_meters=0, duration_seconds=0, source="no_trip")
        # Keep cheap AND nearby candidates. This is bounded shortlist discovery,
        # not proof of a global optimum. All snapshot quotes remain available.
        selections, _, _ = select_prices(
            snapshot.stations,
            search if snapshot.estimate_unrouted_routes else search.model_copy(update={"payment_type": "cash_or_credit"}),
            now,
        )
        unique = {point_key(row.station.location): row.station for row in selections}
        if snapshot.estimate_unrouted_routes:
            estimated = await SearchService(
                SnapshotProvider(snapshot), self.mode, vehicle_profile=snapshot.vehicle
            ).search(search.model_copy(update={"max_results": 100}))
            ordered = {point_key(row.station.location): row.station for row in estimated.results}
            # Keep every point for explicit expansion even beyond the displayed top 100.
            by_price = [*ordered.values(), *(st for key, st in unique.items() if key not in ordered)]
        else:
            by_price = sorted(unique.values(), key=comparison_price)
        by_distance = sorted(unique.values(), key=lambda st: distance_meters(search.origin, st.location))
        chosen = {}
        for cheap, near in zip(by_price, by_distance, strict=True):
            for st in (near, cheap):
                if len(chosen) < route_limit:
                    chosen.setdefault(point_key(st.location), st)
        existing = {point_key(row.via) for row in snapshot.routes}
        pending = [st for st in chosen.values() if point_key(st.location) not in existing]
        pending = pending[:max(0, route_limit - len(snapshot.routes))]

        async def bounded_route(st):
            async with self.route_slots:
                calls["routes"] += int(self.demo is None)
                try:
                    return SnapshotRoute(via=st.location, route=await fetch_route(st.location))
                except ProviderError:
                    snapshot.warnings.append(f"Route unavailable for {st.id}; no automatic retry.")
                    return None

        # Bound upstream concurrency across users, preserve deterministic input order.
        routed = await asyncio.gather(*(bounded_route(st) for st in pending))
        snapshot.routes.extend(row for row in routed if row is not None)
        if len(snapshot.routes) < len(unique):
            snapshot.warnings.append(
                "Unrouted stations use straight-line distance with a 1.3 road factor and 25 mph; traffic, road barriers and queues are not measured."
                if snapshot.estimate_unrouted_routes else "Some eligible stations lack routes; ranking coverage is partial."
            )

    def verify(self, snapshot, signature):
        return self.signer.verify(snapshot, signature)

    async def refresh_prices(self, request):
        return await self.coalesce("refresh-prices:" + request.model_dump_json(), lambda: self._refresh_prices(request))

    async def _refresh_prices(self, request):
        previous = request.snapshot
        self.verify(previous, request.signature)
        values = previous.query.model_dump()
        if request.options is not None:
            values.update(request.options.model_dump(exclude_unset=True))
        values.update(previous.acquisition_options)
        values.update(calculate_routes=False, estimate_unrouted_routes=previous.estimate_unrouted_routes)
        # The signed vehicle configuration and precise trip stay fixed during price refresh.
        fresh = await self.collect(SmartSearch.model_validate(values), previous.vehicle)
        snapshot = fresh.snapshot
        from gaswise.services.pricing.station_comparison import retain_comparisons
        retain_comparisons(previous, snapshot)
        checked = previous.routes_checked_at or previous.collected_at
        snapshot.routes_checked_at = checked
        snapshot.baseline = previous.baseline.model_copy(deep=True) if previous.baseline else None
        snapshot.routes = [row.model_copy(deep=True) for row in previous.routes]
        if previous.baseline is not None:
            if (datetime.now(UTC) - checked).total_seconds() >= 900:
                snapshot.baseline, snapshot.routes = None, []
                snapshot.routes_checked_at = None
                try:
                    await self.collect_routes(snapshot, 20, fresh.upstream_calls)
                except ProviderError:
                    snapshot.baseline = previous.baseline.model_copy(deep=True)
                    snapshot.estimate_unrouted_routes = True
                    snapshot.warnings.append("Route refresh deferred; the older direct-trip baseline is retained and station detours are estimated.")
            else:
                snapshot.warnings.append("Existing routes were retained during price refresh; traffic was not refreshed.")
            fresh.ranking = await self.rank(snapshot, snapshot.query)
        fresh.signature = self.sign(snapshot)
        return fresh

    async def offline_pack(self, request):
        from gaswise.domain.pricing.offline import build_offline_pack
        self.verify(request.snapshot, request.signature)
        snapshot = request.snapshot
        ranking = await self.rank(snapshot, snapshot.query, result_limit=250) if snapshot.baseline else None
        view = SmartResult(snapshot=snapshot, signature=request.signature, ranking=ranking, upstream_calls={})
        return build_offline_pack(snapshot, ranking, view.coverage.station_statuses)

    async def search_stations(self, request):
        from gaswise.services.pricing.station_comparison import search_stations
        return await search_stations(self, request)

    async def add_station(self, request):
        from gaswise.services.pricing.station_comparison import add_station
        return await self.coalesce("add-station:" + request.model_dump_json(), lambda: add_station(self, request))

    async def add_routes(self, request):
        return await self.coalesce(
            "routes:" + request.model_dump_json(), lambda: self.route_snapshot(request)
        )

    async def route_snapshot(self, request):
        self.verify(request.snapshot, request.signature)
        if self.router is None and self.demo is None:
            raise SmartRoutingNotConfiguredError()
        snapshot = request.snapshot.model_copy(deep=True)
        calls = {"gasbuddy_search": 0, "google_nearby": 0, "google_text_search": 0, "routes": 0}
        if snapshot.baseline is None or ("route_limit" in request.model_fields_set and len(snapshot.routes) < request.route_limit):
            await self.collect_routes(snapshot, request.route_limit, calls)
        return SmartResult(
            snapshot=snapshot,
            signature=self.sign(snapshot),
            ranking=await self.rank(snapshot, snapshot.query),
            cache_hits=calls.pop("_cache_hits", 0),
            upstream_calls=calls,
        )

    async def rank(self, snapshot, query, *, result_limit=None):
        if snapshot.baseline is None:
            raise SnapshotNoRoutesError()
        result = await SearchService(
            SnapshotProvider(snapshot), self.mode, vehicle_profile=snapshot.vehicle
        ).search(query, result_limit=result_limit)
        result.source_statuses = snapshot.source_statuses
        for row in [*result.results, *(row for board in result.leaderboards.values() for row in board)]:
            row.regional_benchmark = match_benchmark(row.station, snapshot.regional_averages)
        result.warnings.extend(snapshot.warnings)
        if query.payment_type != snapshot.query.payment_type:
            result.warnings.append(
                "Payment selection changed; only originally collected quotes are available."
            )
        result.generated_at = datetime.now(UTC)
        result.warnings.append(
            "Recalculated from the original snapshot; prices and traffic were not refreshed."
        )
        return result

    async def rerank(self, request):
        snapshot = request.snapshot
        self.verify(snapshot, request.signature)
        values = snapshot.query.model_dump()
        values.update(request.options.model_dump(exclude_unset=True))
        query = Search.model_validate(values)
        result = await self.rank(snapshot, query)
        snapshot = snapshot.model_copy(update={"query": query})
        calls = {"gasbuddy_search": 0, "google_nearby": 0, "google_text_search": 0, "routes": 0}
        if snapshot.vehicle is not None:
            calls["vehicle_catalog_lookup"] = 0
        return SmartResult(
            snapshot=snapshot, signature=self.sign(snapshot), ranking=result, upstream_calls=calls
        )
