"""Bounded route-window discovery, using existing quote acquisition and ranking."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import ceil

from gaswise.contracts.common import Point, Route, SourceStatus, Station
from gaswise.contracts.search import Search, SearchResult, WindowScreenedSearch
from gaswise.domain.ports import (
    PriceSnapshot,
    PriceSource,
    ProviderError,
    RoadGeometry,
    RouteGeometryUnavailable,
    Router,
)
from gaswise.domain.pricing.comparison import distance_meters
from gaswise.services.pricing.collection import collect_prices
from gaswise.services.pricing.search import SearchService

WINDOW_METERS = 8046.72  # 5 miles
MAX_WINDOWS = 5
MAX_ROUTED_POINTS = 5


@dataclass(frozen=True)
class CorridorCoverage:
    windows_planned: int
    windows_checked: int
    partial: bool


@dataclass(frozen=True)
class CorridorResult:
    ranking: SearchResult
    coverage: CorridorCoverage
    routed_candidates: int


def route_windows(points: tuple[Point, ...], window_meters: float = WINDOW_METERS) -> tuple[list[Point], bool]:
    """Sample by traveled distance on the road geometry, not by a straight endpoint chord."""
    segments = [(a, b, distance_meters(a, b)) for a, b in zip(points, points[1:]) if a != b]
    length = sum(length for _, _, length in segments)
    if not segments or length < 100:
        raise RouteGeometryUnavailable("route_geometry_unavailable")
    count = min(MAX_WINDOWS, ceil(length / window_meters) + 1)
    spacing = length / (count - 1)
    windows = [points[0]]
    walked = 0.0
    index = 1
    for a, b, size in segments:
        while index < count - 1 and index * spacing <= walked + size:
            fraction = (index * spacing - walked) / size
            delta = (b.lng - a.lng + 180) % 360 - 180
            windows.append(Point(
                lat=a.lat + (b.lat - a.lat) * fraction,
                lng=(a.lng + delta * fraction + 180) % 360 - 180,
            ))
            index += 1
        walked += size
    windows.append(points[-1])
    return windows, spacing > window_meters


class _CorridorProvider:
    candidate_limit = MAX_ROUTED_POINTS

    def __init__(self, geometry, source, router, window_meters=WINDOW_METERS, *, strict_quotes=True):
        self.geometry, self.source, self.router = geometry, source, router
        self.window_meters, self.strict_quotes = window_meters, strict_quotes
        self.plan, self.partial = route_windows(geometry.points, window_meters)
        self.checked = 0
        self.route_results: dict[tuple[float, float], Route] = {}
        self.failed_routes: set[tuple[float, float]] = set()
        self.route_lock = asyncio.Lock()

    async def route(self, origin, destination, via=None):
        if via is None:
            return self.geometry.baseline
        key = via.lat, via.lng
        # One in-flight route request per search, memoized by physical stop.
        async with self.route_lock:
            if key in self.failed_routes:
                raise ProviderError("corridor_detour_unavailable")
            if key not in self.route_results:
                try:
                    route = await self.router.route(origin, destination, via)
                    if route.duration_basis == "geometric_estimate":
                        raise ProviderError("geometric_detour_not_supported")
                except ProviderError:
                    self.failed_routes.add(key)
                    raise
                self.route_results[key] = route
            return self.route_results[key]

    async def snapshot(self, query):
        quotes: dict[tuple[str, str, str, str, str | None, int | None], Station] = {}
        status: dict[str, SourceStatus] = {}
        for center in self.plan:
            window = Search.model_validate(query.model_dump()).model_copy(update={
                "origin": center, "destination": None, "trip_mode": "round_trip",
                "strategy": "cheapest_overall", "radius_meters": self.window_meters,
                "max_results": 10, "comparison_station_ids": [],
                "postal_code": None, "current_state": None,
            })
            try:
                result = await collect_prices(self.source, window)
            except ProviderError:
                self.partial = True
                continue
            if result.statuses and all(row.status != "ok" for row in result.statuses):
                self.partial = True
                continue
            self.checked += 1
            for row in result.statuses:
                existing = status.get(row.source)
                if existing is None or row.status == "ok":
                    status[row.source] = row
                self.partial |= row.status != "ok"
            for row in result.stations:
                if (
                    distance_meters(center, row.location) > self.window_meters
                    or (self.strict_quotes and (row.price_updated_at is None or row.payment_type != query.payment_type))
                ):
                    continue
                key = row.source, row.id, row.fuel_type, row.payment_type, row.membership_required, row.octane
                previous = quotes.get(key)
                if previous is None or (
                    row.price_updated_at or row.fetched_at, row.fetched_at
                ) >= (previous.price_updated_at or previous.fetched_at, previous.fetched_at):
                    quotes[key] = row
        if not self.checked:
            raise ProviderError("corridor_price_discovery_unavailable")
        stations = list(quotes.values())
        statuses = [
            row.model_copy(update={"quote_count": sum(s.source == row.source for s in stations)})
            for row in status.values()
        ]
        return PriceSnapshot(stations, statuses)

    async def stations(self, query):
        return (await self.snapshot(query)).stations


async def search_route_corridor(
    search: Search,
    *,
    road_geometry: Callable[[Point, Point], Awaitable[RoadGeometry]],
    price_source: PriceSource,
    router: Router,
    mode: str,
    vehicles=None,
    top_tier=None,
) -> CorridorResult:
    """One baseline, up to five windows and five stops; no quote/route logic duplicated."""
    if search.trip_mode != "on_route" or search.destination is None:
        raise ValueError("corridor search requires a trip destination")
    geometry = await validated_geometry(search, road_geometry)
    provider = _CorridorProvider(geometry, price_source, router)
    query = WindowScreenedSearch.model_validate(search.model_dump(include=set(Search.model_fields)))
    ranking = await SearchService(provider, mode, vehicles=vehicles, top_tier=top_tier).search(query)
    return CorridorResult(ranking, CorridorCoverage(len(provider.plan), provider.checked, provider.partial),
                          len(provider.route_results))


async def validated_geometry(search, load):
    geometry = await load(search.origin, search.destination)
    if (
        geometry.baseline.duration_basis == "geometric_estimate"
        or not 2 <= len(geometry.points) <= 20000
        or distance_meters(search.origin, geometry.points[0]) > 1000
        or distance_meters(search.destination, geometry.points[-1]) > 1000
    ):
        raise RouteGeometryUnavailable("route_geometry_unavailable")
    return geometry


async def discover_web_corridor(search, geometry, price_source):
    """Supply ranked smart snapshots with the same sampled candidates as the connector."""
    provider = _CorridorProvider(geometry, price_source, None, search.radius_meters, strict_quotes=False)
    prices = await provider.snapshot(search)
    return prices, CorridorCoverage(len(provider.plan), provider.checked, provider.partial)
