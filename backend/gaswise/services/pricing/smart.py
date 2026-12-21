"""Bounded cached acquisition and signed client-held snapshots; no persistent history."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from time import perf_counter

from gaswise.contracts.common import Route
from gaswise.contracts.search import Search
from gaswise.contracts.smart import (
    RouteDiscovery,
    SmartResult,
    SmartSearch,
    SmartSnapshot,
    SnapshotRoute,
)
from gaswise.domain.ports import (
    PriceSnapshot,
    ProviderError,
    SmartRoutingNotConfiguredError,
    SnapshotNoRoutesError,
    VehicleCatalogNotConfiguredError,
)
from gaswise.domain.pricing.comparison import (
    comparison_price,
    distance_meters,
    select_prices,
)
from gaswise.domain.pricing.offline import build_offline_pack
from gaswise.domain.pricing.payment import snapshot_history
from gaswise.domain.pricing.route_estimates import estimate_route
from gaswise.domain.pricing.top_tier import tag_top_tier
from gaswise.domain.vehicles.fuel_policy import check_vehicle_fuel, resolve_fuel_query
from gaswise.services.pricing.corridor import MAX_ROUTED_POINTS, discover_web_corridor, validated_geometry
from gaswise.services.pricing.discovery import acquire
from gaswise.services.pricing.progressive import ProgressiveSearchManager
from gaswise.services.pricing.regional import address_region, benchmarks, match_benchmark
from gaswise.services.pricing.search import SearchService
from gaswise.services.pricing.shared_cache import cache_observations
from gaswise.services.pricing.signer import SnapshotSigner
from gaswise.services.pricing.source_gate import SourceGate
from gaswise.services.pricing.source_merge import Collection, merge_sources
from gaswise.services.pricing.station_comparison import add_station, retain_comparisons, search_stations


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
        road_geometry=None,
    ):
        self.secret, self.mode = secret, mode
        self.gasbuddy, self.google, self.router, self.demo = gasbuddy, google, router, demo
        self.waze = waze
        self.maps_web = maps_web
        self.vehicles = vehicles
        self.top_tier = top_tier
        self.aaa = aaa
        self.road_geometry = road_geometry
        self.base_collection = None
        self.gate = SourceGate(shared_cache)
        self.signer = SnapshotSigner(secret)
        self.progressive = ProgressiveSearchManager(self)

    # The gate owns cache and refresh state; these read through so there is one source of truth.
    @property
    def shared_cache(self):
        return self.gate.shared_cache

    @shared_cache.setter
    def shared_cache(self, value):
        self.gate.shared_cache = value

    @property
    def hot_refresh(self):
        return self.gate.hot_refresh

    @hot_refresh.setter
    def hot_refresh(self, value):
        self.gate.hot_refresh = value

    def sign(self, snapshot):
        return self.signer.sign(snapshot)

    async def search(self, query):
        return await self.gate.coalesce("search:" + query.model_dump_json(), lambda: self.collect(query))

    async def start_progressive_search(self, query):
        return await self.progressive.start(query)

    async def poll_progressive_search(self, job_id, after_revision=None):
        return await self.progressive.poll(job_id, after_revision=after_revision)

    async def close(self):
        await self.progressive.close()
        await self.gate.close()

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
            query.model_dump(exclude={"estimate_unrouted_routes", "calculate_routes", "discover_along_route", "route_limit", "maps_detail_limit", "discovery_tiles", "force_refresh", "gasbuddy_page_limit", "station_lookup_limit"})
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
        geometry = None
        route_discovery = None
        corridor_requested = (
            query.discover_along_route and query.calculate_routes
            and search.trip_mode == "on_route"
        )
        if corridor_requested:
            route_discovery = RouteDiscovery(scope="near_origin_fallback")
            if self.road_geometry is not None and sources is None:
                try:
                    calls["route_geometry"] = 1
                    geometry = await validated_geometry(search, self.road_geometry)
                except ProviderError:
                    c.warnings.append("Driving geometry unavailable; station discovery was limited to the start area.")
        if geometry is not None:
            prices, coverage = await discover_web_corridor(
                search, geometry, self._window_source(calls, stage_timings)
            )
            c.stations, c.statuses = prices.stations, prices.statuses
            route_discovery = RouteDiscovery(
                scope="sampled_route", windows_planned=coverage.windows_planned,
                windows_checked=coverage.windows_checked, partial=coverage.partial,
            )
        elif self.demo is not None:
            c.stations = await self.demo.stations(search.model_copy(update={"max_results": 10}))
            c.status("synthetic", quote_count=len(c.stations))
        else:
            acquisitions = await acquire(self, search, query, stage_timings, sources)
            await merge_sources(self, acquisitions, c, query, sources)
        await self._enrich(c)
        now = datetime.now(UTC)
        snapshot = SmartSnapshot(
            query=search,
            estimate_unrouted_routes=query.estimate_unrouted_routes and geometry is None,
            route_discovery=route_discovery,
            baseline=geometry.baseline if geometry is not None else None,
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
            limit = (
                min(query.route_limit or MAX_ROUTED_POINTS, MAX_ROUTED_POINTS) if geometry is not None
                else min(query.route_limit, 20) if query.estimate_unrouted_routes else query.route_limit
            )
            await asyncio.gather(
                timed("routes", self.collect_routes(snapshot, limit, calls)),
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

    def _window_source(self, calls, timings):
        service = self

        class SmartWindowSource:
            async def snapshot(self, window):
                if service.demo is not None:
                    stations = await service.demo.stations(window)
                    window_collection = Collection(search=window, calls=calls)
                    window_collection.status("synthetic", quote_count=len(stations))
                    return PriceSnapshot(stations, window_collection.statuses)
                window_query = SmartSearch(
                    **window.model_dump(), discovery_tiles=1, maps_detail_limit=0,
                    station_lookup_limit=0, gasbuddy_page_limit=1,
                )
                window_collection = Collection(search=window, calls=calls)
                acquisitions = await acquire(service, window, window_query, timings, None)
                await merge_sources(service, acquisitions, window_collection, window_query, None)
                return PriceSnapshot(window_collection.stations, window_collection.statuses)

        return SmartWindowSource()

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
                data, hit = await self.gate.cached("aaa:" + state, lambda state=state: self.aaa.averages(state), seconds=21600)
            except ProviderError as error:
                c.count_error("aaa_averages", error)
                snapshot.warnings.append("AAA regional average unavailable for " + state)
                continue
            c.count("aaa_averages", hit)
            snapshot.regional_averages.extend(benchmarks(data, c.search.fuel_type))

    async def collect_routes(self, snapshot, route_limit, calls):
        search = snapshot.pricing_query()
        if snapshot.route_discovery and snapshot.route_discovery.scope == "sampled_route":
            route_limit = min(route_limit, MAX_ROUTED_POINTS)
        now = datetime.now(UTC)
        snapshot.routes_checked_at = snapshot.routes_checked_at or now
        router = self.demo or self.router
        counter_name = getattr(router, "http_counter_name", None)
        if counter_name:
            calls[counter_name] = 0
        destination = search.destination if search.trip_mode == "on_route" else search.origin

        async def fetch_route(via=None):
            try:
                route, hit = await self.gate.cached(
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
            async with self.gate.route_slots:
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
        return await self.gate.coalesce("refresh-prices:" + request.model_dump_json(), lambda: self._refresh_prices(request))

    async def _refresh_prices(self, request):
        previous = request.snapshot
        self.verify(previous, request.signature)
        values = previous.query.model_dump()
        if request.options is not None:
            values.update(request.options.model_dump(exclude_unset=True))
        values.update(previous.acquisition_options)
        if previous.route_discovery is not None:
            values.update(calculate_routes=True, discover_along_route=True, estimate_unrouted_routes=True,
                          route_limit=MAX_ROUTED_POINTS)
            return await self.collect(SmartSearch.model_validate(values), previous.vehicle)
        values.update(calculate_routes=False, estimate_unrouted_routes=previous.estimate_unrouted_routes)
        # The signed vehicle configuration and precise trip stay fixed during price refresh.
        fresh = await self.collect(SmartSearch.model_validate(values), previous.vehicle)
        snapshot = fresh.snapshot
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
        self.verify(request.snapshot, request.signature)
        snapshot = request.snapshot
        ranking = await self.rank(snapshot, snapshot.query, result_limit=250) if snapshot.baseline else None
        view = SmartResult(snapshot=snapshot, signature=request.signature, ranking=ranking, upstream_calls={})
        return build_offline_pack(snapshot, ranking, view.coverage.station_statuses)

    async def search_stations(self, request):
        return await search_stations(self, request)

    async def add_station(self, request):
        return await self.gate.coalesce("add-station:" + request.model_dump_json(), lambda: add_station(self, request))

    async def add_routes(self, request):
        return await self.gate.coalesce(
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
        ).search(snapshot.pricing_query(query), result_limit=result_limit)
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
