"""MCP tool wiring. This module has no default data source and opens no listener."""

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from gaswise.integrations.agent_prices import FuelGrade, Payment, PriceAnswer, PriceQuery
from gaswise.integrations.agent_route import TripAnswer, TripQuery


def build_price_server(
    lookup: Callable[[PriceQuery], Awaitable[PriceAnswer]],
    trip_lookup: Callable[[TripQuery], Awaitable[TripAnswer]] | None = None,
) -> FastMCP:
    server = FastMCP("GasWise")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True))
    async def find_gas_prices(
        postal_code: Annotated[str, Field(pattern=r"^[0-9]{5}$")],
        fuel_type: FuelGrade,
        payment: Payment,
        radius_miles: Annotated[int, Field(ge=1, le=20)] = 5,
        limit: Annotated[int, Field(ge=1, le=5)] = 5,
    ) -> PriceAnswer:
        """Find observed USD/US gallon pump quotes for an exact grade and cash/card basis.
        Order by pump price, not detour cost. Report unavailable or partial data as such.
        Synthetic fixtures are for tests only and are never actual gas prices.
        """
        return await lookup(PriceQuery(
            postal_code=postal_code, fuel_type=fuel_type, payment=payment,
            radius_miles=radius_miles, limit=limit,
        ))

    if trip_lookup is not None:
        _register_route_tool(server, trip_lookup)
    return server


def _register_route_tool(server: FastMCP, lookup: Callable[[TripQuery], Awaitable[TripAnswer]]) -> None:
    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True))
    async def compare_gas_stops_on_route(
        origin: Annotated[str, Field(min_length=2, max_length=120)],
        destination: Annotated[str, Field(min_length=2, max_length=120)],
        payment: Payment,
        fuel_type: FuelGrade | None = None,
        vehicle_id: Annotated[int, Field(gt=0, le=1000000)] | None = None,
        gallons: Annotated[Decimal, Field(gt=0, le=100)] | None = None,
        mpg: Annotated[Decimal, Field(gt=0, le=200)] | None = None,
        time_value_per_hour: Annotated[Decimal, Field(ge=0, le=500)] = Decimal("15"),
    ) -> TripAnswer:
        """Compare verified prices and detours via gas stations for a trip.
        Report search_scope and partial coverage; never claim exhaustive inventory.
        Omit gallons for 10 gal; always disclose the estimate.
        Pass a resolved vehicle ID, or exact fuel grade plus driver-provided MPG.
        """
        quantity = {} if gallons is None else {"gallons": gallons}
        return await lookup(TripQuery(
            origin=origin, destination=destination, payment=payment, fuel_type=fuel_type,
            vehicle_id=vehicle_id, mpg=mpg, time_value_per_hour=time_value_per_hour, **quantity,
        ))
