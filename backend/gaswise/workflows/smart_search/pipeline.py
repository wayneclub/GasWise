"""Resolve search inputs once and evaluate live or signed routes with the same rules."""

import asyncio
from dataclasses import dataclass
from datetime import datetime

from gaswise.contracts.common import Route
from gaswise.contracts.search import Search, SearchResult
from gaswise.contracts.vehicles import VehicleProfile
from gaswise.domain.ports import ProviderError
from gaswise.domain.pricing.offline import comparison_orderings
from gaswise.modules.recommendation.public.queries import (
    Ranking,
    decide,
    displayed,
    fuel_model,
    route_fuel,
    score,
    shortlist,
)
from gaswise.modules.vehicles.public.queries import check_vehicle_fuel, resolve_fuel_query


@dataclass(frozen=True)
class SearchContext:
    query: Search
    vehicle: VehicleProfile | None

    @classmethod
    async def resolve(cls, query, vehicles=None, vehicle=None, *, missing_catalog=None):
        if query.vehicle_id is not None:
            if vehicle is None:
                if vehicles is None:
                    if missing_catalog:
                        raise missing_catalog()
                    raise ProviderError("vehicle_catalog_not_configured")
                vehicle = await vehicles.vehicle(query.vehicle_id)
            if vehicle.id != query.vehicle_id:
                raise ProviderError("vehicle_id_mismatch")
        query = resolve_fuel_query(query, vehicle)
        if vehicle is not None:
            check_vehicle_fuel(vehicle, query)
        return cls(query, vehicle)


def _warnings(mode, query, vehicle, statuses):
    warnings = []
    if vehicle and vehicle.fuel_recommendation:
        warnings.extend(vehicle.fuel_recommendation.assessment_warnings)
    warnings.append(
        "Costs assume fixed purchased gallons and station price for detour fuel; exclude tolls, queues and vehicle wear."
    )
    warnings.append(
        "Source agreement is a rule-based signal, not measured accuracy or proof of independent data feeds."
    )
    if query.allow_unknown_payment:
        warnings.append(
            "Unknown payment conditions were explicitly allowed; confirm the payable price before a detour."
        )
    for status in statuses:
        if status.status != "ok":
            warnings.append(f"{status.source}: {status.status} ({status.detail or 'no data'}).")
    if mode == "demo":
        warnings.append(
            "DEMO: recommendation prices and routes are synthetic; no live price is mixed into demo rankings."
        )
    else:
        warnings.append("Numeric premium octane and membership eligibility may be unverified.")
    if vehicle and vehicle.fuel_recommendation:
        warnings.append(vehicle.fuel_recommendation.note)
    return warnings


async def evaluate_routes(
    context: SearchContext,
    baseline: Route,
    statuses,
    selection,
    lookup_route,
    mode: str,
    now: datetime,
    *,
    candidate_limit=30,
    result_limit=None,
    preview=False,
):
    query, vehicle = context.query, context.vehicle
    selections, excluded, warnings = selection
    warnings.extend(_warnings(mode, query, vehicle, statuses))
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
            route = await lookup_route(selection.station.location)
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
    if preview:
        results, _ = ranking.ordered(query.strategy)
        return displayed(results, query, result_limit)
    ranking.attach_break_even()
    recommendations, leaderboards = ranking.recommendations(statuses)
    results, _ = ranking.ordered(query.strategy)
    page = displayed(results, query, result_limit)
    return SearchResult(
        applied_octane_aki=query.required_octane,
        octane_policy=query.octane_policy,
        generated_at=now,
        mode=mode,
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
