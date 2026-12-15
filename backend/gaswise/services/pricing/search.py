from datetime import UTC, datetime

from gaswise.contracts.common import Route
from gaswise.contracts.search import Search, SearchResult
from gaswise.domain.ports import Provider
from gaswise.domain.pricing.comparison import select_prices
from gaswise.domain.pricing.top_tier import tag_top_tier
from gaswise.services.pricing.collection import collect_prices
from gaswise.workflows.smart_search.pipeline import SearchContext, evaluate_routes


class SearchService:
    def __init__(self, provider: Provider, mode: str, vehicles=None, vehicle_profile=None, top_tier=None):
        self.provider, self.mode = provider, mode
        self.vehicles, self.vehicle_profile = vehicles, vehicle_profile
        self.top_tier = top_tier

    async def search(self, query: Search, *, result_limit: int | None = None) -> SearchResult:
        context = await SearchContext.resolve(query, self.vehicles, self.vehicle_profile)
        query = context.query
        on_route = query.trip_mode == "on_route"
        destination = query.destination if on_route else query.origin
        baseline = (
            await self.provider.route(query.origin, destination)
            if on_route
            else Route(distance_meters=0, duration_seconds=0, source="no_trip")
        )
        snapshot = await collect_prices(self.provider, query)
        stations, statuses = snapshot.stations, snapshot.statuses
        if self.top_tier is not None:
            stations = tag_top_tier(stations, self.top_tier.index)
        now = datetime.now(UTC)
        return await evaluate_routes(
            context, baseline, statuses, select_prices(stations, query, now),
            lambda via: self.provider.route(query.origin, destination, via), self.mode, now,
            candidate_limit=getattr(self.provider, "candidate_limit", 30), result_limit=result_limit,
        )
