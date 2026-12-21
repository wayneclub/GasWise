"""Guarded live acquisition for the read-only Agent Connector."""

from datetime import UTC, datetime

from gaswise.api.locations import LocationResult
from gaswise.api.operations import OperationRunner
from gaswise.app.runtime import Services
from gaswise.app.settings import Settings
from gaswise.contracts.smart import SmartSearch
from gaswise.domain.ports import ProviderError, RouteGeometryUnavailable
from gaswise.integrations.agent_prices import PriceAnswer, PriceQuery, project_exact_prices
from gaswise.integrations.agent_route import TripAnswer, TripQuery, compare_trip_fuel
from gaswise.services.pricing.corridor import CorridorResult, discover_web_corridor, validated_geometry


class GuardedConnector:
    """Enforces connector source allowlists, live-mode isolation, and concurrency limits."""

    def __init__(self, services: Services, settings: Settings, operations: OperationRunner):
        self.services = services
        self.settings = settings
        self.operations = operations
        self.allowed_sources = frozenset(settings.agent_connector_allowed_sources)

    async def find_gas_prices(self, query: PriceQuery) -> PriceAnswer:
        if self.settings.mode == "demo" or not self.allowed_sources or not self.services.locations:
            return PriceAnswer(data_mode="live", coverage="unavailable", result="not_checked")

        try:
            loc = LocationResult(**await self.operations.run(
                lambda: self.services.locations.search(query.postal_code)
            ))
        except (ProviderError, KeyError, TypeError, ValueError):
            return PriceAnswer(data_mode="live", coverage="unavailable", result="not_checked")

        if loc.reason == "unsupported_area" or not loc.candidates:
            return PriceAnswer(data_mode="live", coverage="unsupported_location", result="not_checked")
        if len(loc.candidates) != 1:
            return PriceAnswer(data_mode="live", coverage="unavailable", result="not_checked")

        smart_query = SmartSearch(
            origin=loc.candidates[0].location,
            postal_code=query.postal_code,
            fuel_type=query.fuel_type,
            payment_type=query.payment,
            radius_meters=query.radius_miles * 1609.344,
            calculate_routes=False,
            allow_unknown_payment=False,
            force_refresh=False,
        )
        try:
            result = await self.operations.run(
                lambda: self.services.smart.search(smart_query, sources=self.allowed_sources)
            )
        except ProviderError:
            return PriceAnswer(data_mode="live", coverage="unavailable", result="not_checked")

        return project_exact_prices(
            result,
            query,
            now=datetime.now(UTC),
            allowed_sources=self.allowed_sources,
            data_mode="live",
        )

    async def compare_gas_stops_on_route(self, query: TripQuery) -> TripAnswer:
        if (
            self.settings.mode == "demo"
            or not self.allowed_sources
            or not self.services.locations
        ):
            return TripAnswer(
                data_mode="live",
                status="route_unavailable",
                gallons=query.gallons,
                gallons_basis="provided" if "gallons" in query.model_fields_set else "default_10",
                time_value_per_hour=query.time_value_per_hour,
            )

        async def resolve(text: str) -> LocationResult:
            return LocationResult(**await self.operations.run(
                lambda: self.services.locations.search(text)
            ))

        async def search(smart_query: SmartSearch):
            return await self.operations.run(
                lambda: self.services.smart.search(smart_query, sources=self.allowed_sources)
            )

        corridor_search = None
        if self.settings.route_corridor_enabled and self.services.smart.road_geometry is not None:
            async def _corridor(smart_query: SmartSearch) -> CorridorResult:
                calls: dict[str, int] = {"route_geometry": 1}
                timings: dict[str, float] = {}
                try:
                    geometry = await self.operations.run(
                        lambda: validated_geometry(smart_query, self.services.smart.road_geometry)
                    )
                except ProviderError as exc:
                    raise RouteGeometryUnavailable(str(exc)) from None
                window_source = self.services.smart._window_source(calls, timings)
                prices, coverage = await self.operations.run(
                    lambda: discover_web_corridor(smart_query, geometry, window_source)
                )
                filtered_stations = [s for s in prices.stations if s.source in self.allowed_sources]
                filtered_statuses = [st for st in prices.statuses if st.source in self.allowed_sources]
                if not filtered_statuses:
                    raise ProviderError("connector_sources_unavailable")
                scoped_query = smart_query.model_copy(update={"calculate_routes": False})
                snapshot = await self.operations.run(
                    lambda: self.services.smart.collect(scoped_query, sources=self.allowed_sources)
                )
                snapshot.snapshot.stations = filtered_stations
                snapshot.snapshot.source_statuses = filtered_statuses
                snapshot.snapshot.baseline = geometry.baseline
                await self.operations.run(
                    lambda: self.services.smart.collect_routes(snapshot.snapshot, 5, calls)
                )
                ranking = await self.services.smart.rank(snapshot.snapshot, smart_query)
                return CorridorResult(
                    ranking=ranking,
                    coverage=coverage,
                    routed_candidates=len(snapshot.snapshot.routes),
                )

            corridor_search = _corridor

        return await compare_trip_fuel(
            query,
            resolve=resolve,
            search=search,
            corridor_search=corridor_search,
            data_mode="live",
        )
