from decimal import Decimal

from gaswise.domain.ports import ProviderError
from gaswise.integrations.agent_route import TripQuery, compare_trip_fuel
from gaswise.services.pricing.smart import SmartService
from tests.fixtures.agent_route_server import resolve, trip_lookup
from tests.support.smart import CountingProvider


def trip(**changes) -> TripQuery:
    return TripQuery.model_validate({
        "origin": "DTLA", "destination": "San Gabriel", "payment": "credit",
        "fuel_type": "premium", "mpg": "25",
    } | changes)


async def test_uses_real_gaswise_ranking_and_single_fixture_acquisition():
    provider = CountingProvider()
    smart = SmartService(b"fixture-only", "demo", demo=provider)
    try:
        async def search(query):
            assert query.gallons == 10
            assert query.trip_mode == "on_route"
            assert not query.estimate_unrouted_routes
            assert not query.allow_unknown_payment
            result = await smart.search(query)
            assert result.ranking is not None
            expected.extend(result.ranking.leaderboards[strategy][0] for strategy in ("best_value", "fastest_stop"))
            return result

        expected = []
        answer = await compare_trip_fuel(
            trip(), resolve=resolve, search=search, data_mode="synthetic_fixture",
        )
    finally:
        await smart.close()
    assert answer.status == "compared"
    assert answer.search_scope == "near_origin_not_full_route"
    assert answer.gallons == Decimal(10)
    assert answer.gallons_basis == "default_10"
    assert provider.searches == 1
    assert provider.routes == 5
    assert answer.best_value and answer.fastest_stop
    for actual, row in zip((answer.best_value, answer.fastest_stop), expected, strict=True):
        assert Decimal(actual.quote.price_per_gallon) == row.station.price_per_gallon
        assert actual.fuel_cost_including_detour == row.actual_fuel_cost
        assert actual.extra_driving_minutes == row.extra_travel_minutes


async def test_explicit_gallons_override_default():
    result = await trip_lookup(trip(gallons="12.5"))
    assert result.gallons_basis == "provided"
    assert result.gallons == Decimal("12.5")


async def test_ambiguous_destination_never_runs_search():
    async def must_not_search(query):
        raise AssertionError("unexpected acquisition")

    answer = await compare_trip_fuel(
        trip(destination="sg"), resolve=resolve, search=must_not_search, data_mode="synthetic_fixture",
    )
    assert answer.status == "location_needs_confirmation"
    assert answer.check_location == "destination"
    assert "San Gabriel, CA" in answer.location_options


async def test_missing_route_does_not_invent_comparison():
    async def unavailable(query):
        raise ProviderError("fixture_routes_unavailable")

    answer = await compare_trip_fuel(
        trip(), resolve=resolve, search=unavailable, data_mode="synthetic_fixture",
    )
    assert answer.status == "route_unavailable"
    assert answer.best_value is None
