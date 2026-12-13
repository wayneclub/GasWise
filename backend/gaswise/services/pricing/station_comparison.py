"""Explicit station discovery and comparison, preserving the signed trip and price provenance."""
import json

from gaswise.contracts.common import SourceStatus
from gaswise.contracts.smart import SmartResult, SmartSearch, SnapshotRoute, StationSearchResult
from gaswise.contracts.sources import MapsWebSearch
from gaswise.domain.ports import ProviderError
from gaswise.domain.pricing.comparison import distance_meters, merged_opening
from gaswise.domain.pricing.identity import membership_for_name, site_match


def station_key(station):
    return station.canonical_id or f"{station.source}:{station.id}"


async def discover(service, request):
    service.verify(request.snapshot, request.signature)
    if service.maps_web is None:
        raise ProviderError("station_search_not_configured")
    query = MapsWebSearch(
        origin=request.snapshot.query.origin, fuel_type=request.snapshot.query.fuel_type,
        radius_meters=50000, restrict_radius=False, max_results=5, search_text=request.text,
    )
    data, _ = await service.gate.cached(
        "maps:" + query.model_dump_json(), lambda: service.maps_web.prices(query), seconds=300,
    )
    return data


async def search_stations(service, request):
    data = await discover(service, request)
    return StationSearchResult(candidates=data.inventory[:5])


async def add_station(service, request):
    data = await discover(service, request)
    candidate = next((s for s in data.inventory[:5] if s.place_id == request.place_id), None)
    if candidate is None:
        raise ProviderError("station_search_selection_expired")
    snapshot = request.snapshot.model_copy(deep=True)
    key = "google_places:" + candidate.place_id
    selected = snapshot.query.comparison_station_ids
    if key not in selected and len(selected) >= 5:
        raise ProviderError("station_comparison_limit")
    if len(snapshot.stations) > 975 or len(snapshot.inventory) >= 250:
        raise ProviderError("station_comparison_limit")

    # Reuse the existing grade/payment/source acquisition around the chosen station only.
    # That temporary collection origin must never replace the user's original trip.
    values = snapshot.query.model_dump()
    values.update(origin=candidate.location, radius_meters=600, calculate_routes=False,
                  comparison_station_ids=[], discovery_tiles=1, maps_detail_limit=1,
                  gasbuddy_page_limit=1, station_lookup_limit=0)
    fresh = await service.collect(SmartSearch.model_validate(values), snapshot.vehicle)
    matching = []
    for quote in [*data.stations, *fresh.snapshot.stations]:
        if quote.fuel_type != snapshot.query.fuel_type:
            continue
        if station_key(quote) != key and site_match([candidate], quote) is None:
            continue
        if distance_meters(candidate.location, quote.location) > 75:
            continue
        matching.append(quote.model_copy(update={
            "canonical_id": key, "location": candidate.location,
            "membership_required": quote.membership_required or membership_for_name(candidate.name),
            **merged_opening(candidate, quote),
        }))
    # Source/payment identity is preserved. Unrelated nearby stations are never added.
    quotes = {(s.source, s.id, s.fuel_type, s.payment_type): s for s in snapshot.stations}
    for quote in matching:
        identity = (quote.source, quote.id, quote.fuel_type, quote.payment_type)
        old = quotes.get(identity)
        if old is None or quote.fetched_at >= old.fetched_at:
            quotes[identity] = quote
    if len(quotes) > 1000:
        raise ProviderError("station_comparison_limit")
    snapshot.stations = list(quotes.values())
    inventory = {s.place_id: s for s in snapshot.inventory}
    inventory[candidate.place_id] = candidate
    snapshot.inventory = list(inventory.values())
    snapshot.query.comparison_station_ids = list(dict.fromkeys([*selected, key]))
    statuses = {s.source: s for s in snapshot.source_statuses}
    for status in fresh.snapshot.source_statuses:
        if status.source not in statuses:
            statuses[status.source] = status
    statuses.setdefault('google_maps_web', SourceStatus(source='google_maps_web', status='ok', quote_count=0))
    snapshot.source_statuses = list(statuses.values())
    calls = dict(fresh.upstream_calls)
    calls['routes'] = 0
    router = service.demo or service.router
    if matching and router is not None and len(snapshot.routes) < 100:
        destination = snapshot.query.destination if snapshot.query.trip_mode == 'on_route' else snapshot.query.origin
        def point(p):
            return (p.lat, p.lng) if p else None
        async def fetch_route():
            async with service.gate.route_slots:
                return await router.route(snapshot.query.origin, destination, candidate.location)

        try:
            route, hit = await service.gate.cached(
                "route:" + json.dumps([point(snapshot.query.origin), point(destination), point(candidate.location)]),
                fetch_route, seconds=300,
            )
            calls['routes'] += int(not hit)
            snapshot.routes = [r for r in snapshot.routes if r.via != candidate.location]
            snapshot.routes.append(SnapshotRoute(via=candidate.location, route=route))
        except ProviderError:
            snapshot.warnings.append("Route unavailable for explicitly added station; existing comparisons retained.")
    if snapshot.baseline is None:
        await service.collect_routes(snapshot, 0, calls)
    # Keep the original expiration: adding one station does not refresh existing prices or traffic.
    return SmartResult(snapshot=snapshot, signature=service.sign(snapshot),
                       ranking=await service.rank(snapshot, snapshot.query), upstream_calls=calls)


def retain_comparisons(previous, snapshot):
    """Background nearby-price refresh keeps explicit comparisons with their original timestamps."""
    keys = set(previous.query.comparison_station_ids)
    if not keys:
        return
    quotes = {(s.source, s.id, s.fuel_type, s.payment_type): s for s in snapshot.stations}
    for station in previous.stations:
        if station_key(station) in keys:
            quotes.setdefault((station.source, station.id, station.fuel_type, station.payment_type), station)
    compared = [s for s in quotes.values() if station_key(s) in keys]
    nearby = [s for s in quotes.values() if station_key(s) not in keys]
    snapshot.stations = [*compared, *nearby][:1000]
    inventory = {s.place_id: s for s in snapshot.inventory}
    for station in previous.inventory:
        if 'google_places:' + station.place_id in keys:
            inventory.setdefault(station.place_id, station)
    compared_inventory = [s for s in inventory.values() if 'google_places:' + s.place_id in keys]
    nearby_inventory = [s for s in inventory.values() if 'google_places:' + s.place_id not in keys]
    snapshot.inventory = [*compared_inventory, *nearby_inventory][:250]
