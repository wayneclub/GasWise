import asyncio
from datetime import UTC, datetime

from gaswise.contracts.common import Route
from gaswise.contracts.search import Search, SearchResult
from gaswise.domain.ports import Provider, ProviderError
from gaswise.domain.pricing.comparison import select_prices
from gaswise.domain.pricing.fuel import fuel_model, route_fuel
from gaswise.domain.pricing.offline import comparison_orderings
from gaswise.domain.pricing.ranking import Ranking, decide, displayed, score, shortlist
from gaswise.domain.pricing.top_tier import tag_top_tier
from gaswise.domain.vehicles.fuel_policy import check_vehicle_fuel, resolve_fuel_query
from gaswise.services.pricing.collection import collect_prices


class SearchService:
    def __init__(self, provider: Provider, mode: str, vehicles=None, vehicle_profile=None, top_tier=None):
        self.provider, self.mode = provider, mode
        self.vehicles, self.vehicle_profile = vehicles, vehicle_profile
        self.top_tier = top_tier

    async def _vehicle(self, query):
        vehicle = self.vehicle_profile
        if query.vehicle_id is None:
            return vehicle
        if vehicle is None:
            if self.vehicles is None:
                raise ProviderError("vehicle_catalog_not_configured")
            vehicle = await self.vehicles.vehicle(query.vehicle_id)
        if vehicle.id != query.vehicle_id:
            raise ProviderError("vehicle_id_mismatch")
        return vehicle

    def _warnings(self, query, vehicle, statuses):
        warnings = []
        if vehicle and vehicle.fuel_recommendation:
            warnings.extend(vehicle.fuel_recommendation.assessment_warnings)
        warnings.append(
            "Costs assume fixed purchased gallons and station price for detour fuel; exclude tolls, queues and vehicle wear."
        )
        warnings.append("Source agreement is a rule-based signal, not measured accuracy or proof of independent data feeds.")
        if query.allow_unknown_payment:
            warnings.append("Unknown payment conditions were explicitly allowed; confirm the payable price before a detour.")
        for status in statuses:
            if status.status != "ok":
                warnings.append(f"{status.source}: {status.status} ({status.detail or 'no data'}).")
        if self.mode == "demo":
            warnings.append("DEMO: recommendation prices and routes are synthetic; no live price is mixed into demo rankings.")
        else:
            warnings.append("Numeric premium octane and membership eligibility may be unverified.")
        if vehicle and vehicle.fuel_recommendation:
            warnings.append(vehicle.fuel_recommendation.note)
        return warnings

    async def search(self, query: Search, *, result_limit: int | None = None) -> SearchResult:
        vehicle = await self._vehicle(query)
        query = resolve_fuel_query(query, vehicle)
        if vehicle is not None:
            check_vehicle_fuel(vehicle, query)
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
        selections, excluded, warnings = select_prices(stations, query, now)
        warnings.extend(self._warnings(query, vehicle, statuses))
        candidate_limit = getattr(self.provider, "candidate_limit", 30)
        if len(selections) > candidate_limit:
            selections = shortlist(selections, query, candidate_limit)
            warnings.append(f"Candidate limit: only the nearest {candidate_limit} merged stations were routed.")
        consumption = fuel_model(query, vehicle)
        if vehicle is None and query.mpg is None and not query.fuel_cycles:
            warnings.append("No vehicle or MPG was provided; using the legacy 20 MPG assumption.")
        baseline_fuel = route_fuel(baseline, consumption)
        warnings.append(
            "Fuel uses aggregate MPG, not route-specific traffic/grade/weather simulation; "
            "traffic time affects time cost only."
        )

        async def evaluate(selection):
            try:
                route = await self.provider.route(query.origin, destination, selection.station.location)
            except ProviderError:
                warnings.append(f"Route unavailable for station {selection.station.id}; excluded from ranking.")
                return None
            return score(selection, route, baseline, baseline_fuel, consumption, query, now)

        rows, costs = [], {}
        for scored in await asyncio.gather(*(evaluate(s) for s in selections)):
            if scored is None:
                excluded += 1
                continue
            row, cost = scored
            rows.append(row)
            costs[row.price_comparison.station_key] = cost
        ranking = Ranking(rows, costs, query)
        ranking.attach_break_even()
        recommendations, leaderboards = ranking.recommendations(statuses)
        results, _ = ranking.ordered(query.strategy)
        page = displayed(results, query, result_limit)
        return SearchResult(
            applied_octane_aki=query.required_octane,
            octane_policy=query.octane_policy,
            generated_at=now,
            mode=self.mode,
            strategy=query.strategy,
            baseline_route=baseline,
            results=page,
            comparison_orderings=comparison_orderings(page, query.comparison_station_ids),
            warnings=warnings,
            excluded_count=excluded,
            source_statuses=statuses,
            decision=decide(results, statuses, query.strategy),
            recommendations=recommendations,
            leaderboards=leaderboards,
            vehicle=vehicle,
        )
