"""Synthetic combined MCP tools; all route and price providers are fixtures."""

from gaswise.api.locations import LocationCandidate, LocationResult
from gaswise.contracts.common import Point
from gaswise.integrations.agent_route import TripAnswer, TripQuery, compare_trip_fuel
from gaswise.services.pricing.smart import SmartService
from tests.fixtures.agent_price_server import lookup
from tests.support.smart import CountingProvider

ORIGIN = LocationCandidate(id="fixture-dtla", label="Downtown Los Angeles", location=Point(lat=34, lng=-118))
DESTINATION = LocationCandidate(
    id="fixture-san-gabriel", label="San Gabriel, CA", location=Point(lat=34.1, lng=-118.1),
)


async def resolve(place: str) -> LocationResult:
    options = {
        "dtla": [ORIGIN],
        "san gabriel": [DESTINATION],
        "sg": [DESTINATION, ORIGIN],
    }
    return LocationResult(candidates=options.get(place.casefold(), []), source="synthetic_fixture")


async def trip_lookup(request: TripQuery) -> TripAnswer:
    smart = SmartService(b"fixture-only", "demo", demo=CountingProvider())
    try:
        return await compare_trip_fuel(
            request, resolve=resolve, search=smart.search, data_mode="synthetic_fixture",
        )
    finally:
        await smart.close()


if __name__ == "__main__":
    from gaswise.integrations.mcp_prices import build_price_server

    build_price_server(lookup, trip_lookup).run(transport="stdio")
