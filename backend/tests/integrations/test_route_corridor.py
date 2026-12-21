from decimal import Decimal

import httpx
import pytest

from gaswise.contracts.common import Point
from gaswise.domain.ports import ProviderError, RoadGeometry, RouteGeometryUnavailable
from gaswise.domain.pricing.comparison import distance_meters
from gaswise.integrations.agent_route import TripQuery, compare_trip_fuel
from gaswise.providers.google.places import GoogleProvider
from gaswise.services.pricing.corridor import MAX_WINDOWS, WINDOW_METERS, route_windows
from tests.fixtures.agent_corridor_server import CorridorFixture, trip_lookup
from tests.fixtures.agent_route_server import resolve
from tests.fixtures.agent_route_server import trip_lookup as origin_trip_lookup


def request():
    return TripQuery(origin="DTLA", destination="San Gabriel", fuel_type="premium", mpg=25, payment="credit")


async def test_beyond_origin_wins_off_corridor_excluded_and_no_duplicate_routes():
    fixture = CorridorFixture()

    async def no_origin_search(query):
        raise AssertionError("unexpected fallback")

    answer = await compare_trip_fuel(
        request(), resolve=resolve, search=no_origin_search, corridor_search=fixture.search_corridor,
        data_mode="synthetic_fixture",
    )
    assert answer.status == "compared"
    assert answer.search_scope == "sampled_driving_route"
    assert answer.best_value.quote.station_name == "Simulated Mid-Route Station"
    assert answer.fastest_stop.quote.station_name == "Simulated Start Station"
    assert answer.gallons == Decimal("10")
    assert answer.route_windows_checked == answer.route_windows_planned == len(fixture.windows)
    assert not answer.route_windows_partial
    assert fixture.geometry_calls == 1
    assert fixture.near_origin in fixture.detours and fixture.beyond_origin in fixture.detours
    assert len(fixture.detours) == 2  # Station appears in overlapping windows, but routed once.
    assert distance_meters(fixture.near_origin, fixture.beyond_origin) > WINDOW_METERS


def test_long_trip_window_budget_is_explicitly_partial():
    windows, partial = route_windows((Point(lat=34, lng=-118), Point(lat=38, lng=-119)))
    assert len(windows) == MAX_WINDOWS and partial


def test_missing_geometry_must_not_generate_a_straight_line():
    with pytest.raises(RouteGeometryUnavailable):
        route_windows((Point(lat=34, lng=-118),))


async def test_failed_window_marks_discovery_partial():
    class Source(CorridorFixture):
        async def stations(self, query):
            if query.origin == self.near_origin:
                raise ProviderError("fixture_window_unavailable")
            return await super().stations(query)

    async def no_origin_search(query):
        raise AssertionError("unexpected fallback")

    fixture = Source()
    answer = await compare_trip_fuel(
        request(), resolve=resolve, search=no_origin_search, corridor_search=fixture.search_corridor,
        data_mode="synthetic_fixture",
    )
    assert answer.status == "compared"
    assert answer.route_windows_partial
    assert answer.route_windows_checked == answer.route_windows_planned - 1


async def test_geometry_missing_falls_back_to_explicit_origin_only():
    async def missing(query):
        raise RouteGeometryUnavailable()

    async def origin_search(query):
        # Exercise the existing SmartService fallback; independent assertions live in test_agent_route.
        from gaswise.services.pricing.smart import SmartService
        from tests.support.smart import CountingProvider

        service = SmartService(b"fixture-only", "demo", demo=CountingProvider())
        try:
            return await service.search(query)
        finally:
            await service.close()

    expected = await origin_trip_lookup(request())
    result = await compare_trip_fuel(
        request(), resolve=resolve, search=origin_search, corridor_search=missing, data_mode="synthetic_fixture",
    )
    assert result.search_scope == expected.search_scope == "near_origin_not_full_route"
    assert result.route_windows_planned is None


async def test_google_geometry_uses_existing_router_adapter_and_official_geojson():
    import json
    calls = []

    def handler(req):
        calls.append(req)
        assert json.loads(req.content)["polylineEncoding"] == "GEO_JSON_LINESTRING"
        assert req.headers["X-Goog-FieldMask"] == "routes.distanceMeters,routes.duration,routes.polyline.geoJsonLinestring"
        return httpx.Response(200, json={"routes": [{
            "distanceMeters": 18000, "duration": "1200s", "polyline": {"geoJsonLinestring": {
                "type": "LineString", "coordinates": [[-118, 34], [-118, 34.15], [-118.1, 34.1]],
            }},
        }]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await GoogleProvider(client, "fake").road_geometry(
            Point(lat=34, lng=-118), Point(lat=34.1, lng=-118.1),
        )
    assert isinstance(result, RoadGeometry)
    assert len(calls) == 1 and result.baseline.duration_seconds == 1200
    assert result.points[1] == Point(lat=34.15, lng=-118)


async def test_connector_route_fixture_uses_corridor_strategy():
    result = await trip_lookup(request())
    assert result.best_value.quote.station_name == "Simulated Mid-Route Station"
    assert result.route_windows_checked > 1
