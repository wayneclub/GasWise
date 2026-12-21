"""Coordinate acquisition, optional routing and signed delivery through injected operations."""

import asyncio
from datetime import UTC, datetime
from time import perf_counter

from gaswise.contracts.search import Search
from gaswise.contracts.smart import SmartResult, SmartSnapshot
from gaswise.domain.ports import SmartRoutingNotConfiguredError, VehicleCatalogNotConfiguredError
from gaswise.shared.signing import SNAPSHOT_TTL
from gaswise.workflows.smart_search.pipeline import SearchContext


async def collect_search(
    query,
    *,
    vehicles,
    vehicle_override,
    sources,
    routing_enabled,
    candidates,
    observations,
    routes,
    regional,
    sign,
    rank,
    shadow,
):
    started = perf_counter()
    stage_timings = {}
    if query.calculate_routes and not routing_enabled:
        # Fail before collecting any price or Places data.
        raise SmartRoutingNotConfiguredError()
    search = Search.model_validate(
        query.model_dump(
            exclude={
                "estimate_unrouted_routes",
                "calculate_routes",
                "discover_along_route",
                "route_limit",
                "maps_detail_limit",
                "discovery_tiles",
                "force_refresh",
                "gasbuddy_page_limit",
                "station_lookup_limit",
            }
        )
    )
    context = await SearchContext.resolve(
        search, vehicles, vehicle_override, missing_catalog=VehicleCatalogNotConfiguredError
    )
    search, vehicle = context.query, context.vehicle
    calls = {"gasbuddy_search": 0, "google_nearby": 0, "google_text_search": 0, "routes": 0}
    if vehicle is not None:
        calls["vehicle_catalog_lookup"] = int(vehicle_override is None)
    c = await candidates(context, query, calls, stage_timings, sources)
    now = datetime.now(UTC)
    snapshot = SmartSnapshot(
        query=search,
        estimate_unrouted_routes=query.estimate_unrouted_routes and getattr(c, "baseline", None) is None,
        route_discovery=getattr(c, "route_discovery", None),
        baseline=getattr(c, "baseline", None),
        acquisition_options={
            key: getattr(query, key)
            for key in ("gasbuddy_page_limit", "discovery_tiles", "maps_detail_limit", "station_lookup_limit")
        },
        stations=c.stations,
        source_statuses=c.statuses,
        source_cache=observations or {},
        collected_at=now,
        expires_at=now + SNAPSHOT_TTL,
        warnings=c.warnings,
        unlocated_gasbuddy=c.unlocated[:100],
        discovery_area_covered=c.discovery_area_covered,
        discovery_metrics=c.discovery_metrics,
        inventory=c.maps_inventory,
        vehicle=vehicle,
    )
    discovery_done = perf_counter()

    async def timed(name, operation):
        started = perf_counter()
        try:
            await operation
        finally:
            stage_timings[name] = round((perf_counter() - started) * 1000, 1)

    if query.calculate_routes:
        await asyncio.gather(
            timed(
                "routes",
                routes(
                    snapshot,
                    getattr(c, "corridor_route_limit", None)
                    or (min(query.route_limit, 20) if query.estimate_unrouted_routes else query.route_limit),
                    calls,
                ),
            ),
            timed("aaa_averages", regional(snapshot, c)),
        )
    else:
        await timed("aaa_averages", regional(snapshot, c))
    routes_done = perf_counter()
    signature = sign(snapshot)
    ranking = await rank(snapshot, search) if query.calculate_routes else None
    if shadow:
        await shadow(snapshot, ranking)
    timings_ms = {
        "discovery": round((discovery_done - started) * 1000, 1),
        "routes_and_averages": round((routes_done - discovery_done) * 1000, 1),
        "ranking": round((perf_counter() - routes_done) * 1000, 1),
        **stage_timings,
        "total": round((perf_counter() - started) * 1000, 1),
    }
    return SmartResult(
        snapshot=snapshot,
        signature=signature,
        ranking=ranking,
        cache_hits=calls.pop("_cache_hits", 0),
        upstream_calls=calls,
        timings_ms=timings_ms,
    )
