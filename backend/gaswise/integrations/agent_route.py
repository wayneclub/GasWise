"""Compose existing GasWise location and on-route search APIs; no provider logic."""

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from gaswise.api.locations import LocationCandidate, LocationResult
from gaswise.contracts.common import Model
from gaswise.contracts.search import RankedStation
from gaswise.contracts.smart import SmartResult, SmartSearch
from gaswise.domain.ports import ProviderError, RouteGeometryUnavailable
from gaswise.integrations.agent_prices import FuelGrade, Payment, PriceQuote
from gaswise.services.pricing.corridor import CorridorResult

RouteResolver = Callable[[str], Awaitable[LocationResult]]
RouteSearch = Callable[[SmartSearch], Awaitable[SmartResult]]


class TripQuery(Model):
    origin: str = Field(min_length=2, max_length=120)
    destination: str = Field(min_length=2, max_length=120)
    payment: Payment
    fuel_type: FuelGrade | None = None
    vehicle_id: int | None = Field(default=None, gt=0, le=1000000)
    mpg: Decimal | None = Field(default=None, gt=0, le=200)
    gallons: Decimal = Field(default=Decimal("10"), gt=0, le=100)
    time_value_per_hour: Decimal = Field(default=Decimal("15"), ge=0, le=500)

    @model_validator(mode="after")
    def require_vehicle_or_fuel_and_mpg(self):
        if self.vehicle_id is None and (self.fuel_type is None or self.mpg is None):
            raise ValueError("provide a confirmed vehicle_id or both fuel_type and estimated mpg")
        return self


class TripStop(Model):
    quote: PriceQuote
    extra_driving_minutes: Decimal
    detour_fuel_cost: Decimal
    fuel_cost_including_detour: Decimal
    estimated_card_reward: Decimal
    comparison_cost_including_time: Decimal
    fuel_savings_vs_fastest: Decimal | None = None
    estimated_mpg: Decimal | None = None


class TripAnswer(Model):
    data_mode: Literal["synthetic_fixture", "live"]
    status: Literal[
        "compared", "location_needs_confirmation", "location_unavailable",
        "route_unavailable", "no_verified_stops",
    ]
    search_scope: Literal["near_origin_not_full_route", "sampled_driving_route"] = "near_origin_not_full_route"
    route_windows_planned: int | None = None
    route_windows_checked: int | None = None
    route_windows_partial: bool | None = None
    gallons: Decimal
    gallons_basis: Literal["default_10", "provided"]
    check_location: Literal["origin", "destination"] | None = None
    location_options: list[str] = Field(default_factory=list, max_length=5)
    best_value: TripStop | None = None
    fastest_stop: TripStop | None = None
    evaluated_stops: int = 0
    time_value_per_hour: Decimal


def _stop(row: RankedStation, payment: Payment, fastest: RankedStation | None) -> TripStop:
    station = row.station
    reference = row.break_even
    return TripStop(
        quote=PriceQuote(
            station_id=row.price_comparison.station_key if row.price_comparison else station.id,
            station_name=station.name, address=station.address, fuel_type=station.fuel_type,
            payment=payment, price_per_gallon=format(station.price_per_gallon, "f"),
            source=station.source, attribution=station.attribution, reported_at=station.price_updated_at,
            retrieved_at=station.fetched_at,
        ),
        extra_driving_minutes=row.extra_travel_minutes, detour_fuel_cost=row.detour_fuel_cost,
        fuel_cost_including_detour=row.actual_fuel_cost, estimated_card_reward=row.credit_cashback_amount,
        comparison_cost_including_time=row.generalized_trip_cost, estimated_mpg=row.mpg_used,
        fuel_savings_vs_fastest=(
            reference.fuel_savings_at_requested_gallons
            if reference and fastest and fastest.price_comparison
            and reference.reference_station_key == fastest.price_comparison.station_key else None
        ),
    )


async def compare_trip_fuel(
    request: TripQuery, *, resolve: RouteResolver, search: RouteSearch,
    data_mode: Literal["synthetic_fixture", "live"],
    corridor_search: Callable[[SmartSearch], Awaitable[CorridorResult]] | None = None,
) -> TripAnswer:
    def answer(status, **kwargs):
        return TripAnswer(
            data_mode=data_mode, status=status, gallons=request.gallons,
            gallons_basis="provided" if "gallons" in request.model_fields_set else "default_10",
            time_value_per_hour=request.time_value_per_hour, **kwargs,
        )

    locations: list[LocationCandidate] = []
    for key in ("origin", "destination"):
        try:
            result = await resolve(getattr(request, key))
        except ProviderError:
            return answer("location_unavailable", check_location=key)
        if not result.candidates:
            return answer("location_unavailable", check_location=key)
        if len(result.candidates) != 1:
            return answer(
                "location_needs_confirmation", check_location=key,
                location_options=[item.label for item in result.candidates[:5]],
            )
        locations.append(result.candidates[0])
    query = SmartSearch(
        origin=locations[0].location, destination=locations[1].location, trip_mode="on_route",
        strategy="best_value", fuel_type=request.fuel_type, payment_type=request.payment,
        vehicle_id=request.vehicle_id, mpg=request.mpg, gallons=request.gallons,
        time_value_per_hour=request.time_value_per_hour,
        calculate_routes=True, estimate_unrouted_routes=False, route_limit=5,
        radius_meters=8046.72, allow_unknown_payment=False,
    )
    scope = {}
    corridor = None
    try:
        if corridor_search is not None:
            try:
                corridor = await corridor_search(query)
            except RouteGeometryUnavailable:
                pass  # Existing near-origin mode is a labeled fallback, not corridor coverage.
        if corridor is None:
            baseline_result = await search(query)
            ranking = baseline_result.ranking
            count = len(baseline_result.snapshot.routes)
        else:
            ranking = corridor.ranking
            count = corridor.routed_candidates
            scope = {
                "search_scope": "sampled_driving_route",
                "route_windows_planned": corridor.coverage.windows_planned,
                "route_windows_checked": corridor.coverage.windows_checked,
                "route_windows_partial": corridor.coverage.partial,
            }
    except ProviderError:
        return answer("route_unavailable")
    if (
        not ranking or ranking.baseline_route.duration_basis == "geometric_estimate"
        or (data_mode == "live" and ranking.mode == "demo")
    ):
        return answer("route_unavailable")

    def verified(row: RankedStation):
        reported = row.station.price_updated_at
        return (
            row.station.payment_type == request.payment
            and reported is not None
            and -300 <= (ranking.generated_at - reported).total_seconds() < 86400
            and row.route.duration_basis != "geometric_estimate"
        )

    best = [row for row in ranking.leaderboards.get("best_value", []) if verified(row)]
    fastest = next((r for r in ranking.leaderboards.get("fastest_stop", []) if verified(r)), None)
    if not best or fastest is None:
        return answer("no_verified_stops", **scope)
    return answer(
        "compared", best_value=_stop(best[0], request.payment, fastest),
        fastest_stop=_stop(fastest, request.payment, fastest), evaluated_stops=count, **scope,
    )
