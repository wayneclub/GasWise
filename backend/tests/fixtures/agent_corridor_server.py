"""Fixture-only route corridor with a bend and a winning stop beyond the origin radius."""

from datetime import UTC, datetime

from gaswise.contracts.common import Point, Route, Station
from gaswise.contracts.smart import SmartSearch
from gaswise.domain.ports import RoadGeometry
from gaswise.integrations.agent_route import TripQuery, compare_trip_fuel
from gaswise.services.pricing.corridor import search_route_corridor
from tests.fixtures.agent_price_server import lookup
from tests.fixtures.agent_route_server import DESTINATION, ORIGIN, resolve


class CorridorFixture:
    near_origin = ORIGIN.location
    beyond_origin = Point(lat=34.14, lng=-118)
    bend = Point(lat=34.15, lng=-118)

    def __init__(self):
        self.geometry_calls = 0
        self.windows = []
        self.detours = []

    async def road_geometry(self, origin, destination):
        assert origin == ORIGIN.location and destination == DESTINATION.location
        self.geometry_calls += 1
        return RoadGeometry(
            Route(distance_meters=26000, duration_seconds=1700, source="synthetic"),
            (origin, self.bend, destination),
        )

    async def stations(self, query):
        assert query.postal_code is None and query.current_state is None
        self.windows.append(query.origin)
        now = datetime.now(UTC)
        return [
            Station(
                id=id_, name=name, location=location, price_per_gallon=price,
                fuel_type="premium", payment_type="credit", source="synthetic",
                price_updated_at=now, fetched_at=now,
            )
            for id_, name, location, price in [
                ("near", "Simulated Start Station", self.near_origin, "5.50"),
                ("bend", "Simulated Mid-Route Station", self.beyond_origin, "4.50"),
                ("off", "Simulated Off-Corridor Station", Point(lat=34.30, lng=-118), "2.50"),
            ]
        ]

    async def route(self, origin, destination, via=None):
        assert via is not None
        self.detours.append(via)
        return Route(
            distance_meters=26100, duration_seconds=1710 if via == self.near_origin else 1715,
            source="synthetic",
        )

    async def search_corridor(self, query: SmartSearch):
        return await search_route_corridor(
            query, road_geometry=self.road_geometry, price_source=self, router=self, mode="demo",
        )


async def trip_lookup(request: TripQuery):
    fixture = CorridorFixture()

    async def unexpected_fallback(query):
        raise AssertionError("corridor fixture must not run an origin-only search")

    return await compare_trip_fuel(
        request, resolve=resolve, search=unexpected_fallback,
        corridor_search=fixture.search_corridor, data_mode="synthetic_fixture",
    )


if __name__ == "__main__":
    from gaswise.integrations.mcp_prices import build_price_server

    build_price_server(lookup, trip_lookup).run(transport="stdio")
