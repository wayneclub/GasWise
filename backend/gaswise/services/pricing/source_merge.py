"""Turn acquired source responses into one station list, one source at a time.

Each merge step reads the shared Collection and appends stations, statuses, warnings and
upstream call counts. Order matters: GasBuddy quotes are linked to Maps inventory, and Waze
quotes are linked to both, so callers run the steps in the order SmartService uses.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from gaswise.contracts.common import Point, SourceStatus, Station
from gaswise.contracts.sources import GooglePriceSearch, MapsWebSearch
from gaswise.domain.ports import ProviderError
from gaswise.domain.pricing.comparison import distance_meters, ineligible, merged_opening, search_limit_meters
from gaswise.domain.pricing.identity import inventory_match, located_inventory_match, site_match
from gaswise.services.pricing.discovery import acquired

MAPS_INVENTORY_LIMIT = 250


@dataclass
class Collection:
    search: object
    calls: dict
    statuses: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    stations: list = field(default_factory=list)
    unlocated: list = field(default_factory=list)
    maps_inventory: list = field(default_factory=list)
    # Crosswalks use every discovered place; the snapshot keeps only the nearest ones.
    matching_inventory: list = field(default_factory=list)
    discovery_area_covered: float | None = None
    discovery_metrics: dict = field(default_factory=dict)

    def count(self, name, hit):
        """One upstream attempt: a cache hit costs no request."""
        self.calls[name] = self.calls.get(name, 0) + int(not hit)
        self.calls["_cache_hits"] = self.calls.get("_cache_hits", 0) + int(hit)

    def count_error(self, name, error):
        self.count(name, getattr(error, "cache_hit", False))

    def status(self, source, ok=True, quote_count=0, detail=None):
        self.statuses.append(
            SourceStatus(source=source, status="ok" if ok else "unavailable", quote_count=quote_count, detail=detail)
        )


def gasbuddy_station(quote, matched=None):
    """GasBuddy's own coordinates place a quote; a matched Google place adds identity and ratings."""
    common = dict(
        id=quote.id,
        name=quote.name,
        address=quote.address,
        price_per_gallon=quote.price_per_gallon,
        fuel_type=quote.fuel_type,
        payment_type=quote.payment_type,
        price_updated_at=quote.price_updated_at,
        fetched_at=quote.fetched_at,
        source="gasbuddy_web",
        membership_required=quote.membership_required,
    )
    if matched is None:
        return Station(
            **common,
            canonical_id=f"gasbuddy:{quote.id}",
            location=quote.location,
            attribution=["GasBuddy"],
            details={"source_url": quote.source_url, "location_source": "gasbuddy_web"},
        )
    return Station(
        **common,
        canonical_id=f"google_places:{matched.place_id}",
        location=matched.location,
        attribution=["GasBuddy", "Google Maps"],
        rating=matched.rating,
        review_count=matched.review_count,
        rating_source=matched.rating_source,
        details={
            "opening_status": matched.opening_status,
            "source_url": quote.source_url,
            "location_source_name": matched.name,
            "location_source": "google_maps_web",
        },
        **merged_opening(matched),
    )


def read_gasbuddy(acquisitions, c: Collection):
    """Raw GasBuddy quotes, or None. Ranking choices are not applied at acquisition time."""
    try:
        raw, hit = acquired(acquisitions, "gasbuddy")
    except ProviderError as error:
        c.count_error("gasbuddy_search", error)
        c.status("gasbuddy_web", ok=False, detail=str(error))
        return None
    c.count("gasbuddy_search", hit)
    c.calls["gasbuddy_pages"] = raw.page_requests if not hit else 0
    c.warnings.extend(raw.warnings)
    return raw


async def merge_maps(service, acquisitions, c: Collection, raw, query):
    """Maps website discovery. Never falls back to paid Places calls after a website failure."""
    c.calls["google_maps_web_search"] = 0
    c.calls["google_maps_web_details"] = 0
    search = c.search
    limit = search_limit_meters(search)
    try:
        # Each website response is one bounded page; discovery reports how much
        # of the area those pages proved complete, never claims exhaustiveness.
        outcomes, c.discovery_area_covered = acquired(acquisitions, "maps")
        inventory_by_id, quotes_by_id = {}, {}
        detail_requests = 0
        tile = None
        for index, outcome in enumerate(outcomes):
            if isinstance(outcome, ProviderError):
                c.count_error("google_maps_web_search", outcome)
                c.warnings.append(f"Discovery stopped for viewport {index + 1}: {outcome}")
                continue
            tile, hit = outcome
            c.discovery_metrics.update(tile.discovery_metrics)
            c.count("google_maps_web_search", hit)
            detail_requests += tile.detail_requests if not hit else 0
            for item in tile.inventory:
                if distance_meters(search.origin, item.location) <= limit:
                    old = inventory_by_id.get(item.place_id)
                    inventory_by_id[item.place_id] = item.model_copy(update=merged_opening(old, item)) if old else item
            for item in tile.stations:
                if distance_meters(search.origin, item.location) <= limit:
                    key = (item.source, item.id, item.payment_type)
                    old = quotes_by_id.get(key)
                    quotes_by_id[key] = item.model_copy(update=merged_opening(old, item)) if old else item
        if not inventory_by_id and tile is None:
            raise ProviderError("google_maps_web_discovery_unavailable")
        if c.discovery_area_covered < 0.995:
            c.warnings.append(
                f"Maps discovery surveyed an estimated {c.discovery_area_covered:.0%} of the search area within its "
                "request budget; stations farther out may be missing."
            )
        c.calls["google_maps_web_station_lookup"] = 0
        if raw is not None and query.station_lookup_limit:
            await lookup_missing_addresses(service, c, raw, query, inventory_by_id, quotes_by_id)
        c.discovery_metrics["maps_inventory_truncated"] = max(0, len(inventory_by_id) - MAPS_INVENTORY_LIMIT)
        if c.discovery_metrics.get("maps_known_missing", 0):
            c.warnings.append(
                f"{c.discovery_metrics['maps_known_missing']} previously known Maps stations were not rediscovered; "
                "retained inventory is labeled separately without current prices or opening claims."
            )
        c.maps_inventory = sorted(
            inventory_by_id.values(),
            key=lambda item: (item.discovery_state == "known", distance_meters(search.origin, item.location)),
        )[:MAPS_INVENTORY_LIMIT]
        c.matching_inventory = [item for item in inventory_by_id.values() if item.discovery_state == "observed"]
        c.stations.extend(quotes_by_id.values())
        c.warnings.extend(tile.warnings)
        c.calls["google_maps_web_details"] = detail_requests
        c.status("google_maps_web", quote_count=len(quotes_by_id))
    except ProviderError as error:
        c.status("google_maps_web", ok=False, detail=str(error))


async def lookup_missing_addresses(service, c: Collection, raw, query, inventory_by_id, quotes_by_id):
    """A small, explicit address lookup budget recovers stations omitted from generic Maps
    viewports. Requires the same full US address."""
    search = c.search
    known_zips = {item.address.rsplit(" ", 1)[-1][:5] for item in inventory_by_id.values() if item.address}
    candidates = {}
    now = datetime.now(UTC)
    for quote in raw.prices:
        age = (now - quote.price_updated_at).total_seconds() / 60 if quote.price_updated_at else None
        if (
            quote.location is not None
            or age is None
            or age < -5
            or age > search.max_price_age_minutes
            or inventory_match(list(inventory_by_id.values()), quote.address)
        ):
            continue
        candidates.setdefault(quote.address, quote)
    ordered = sorted(candidates.values(), key=lambda q: (q.postal_code[:5] not in known_zips, q.price_per_gallon))
    for quote in ordered[: query.station_lookup_limit]:
        lookup = MapsWebSearch(
            origin=search.origin,
            fuel_type=search.fuel_type,
            radius_meters=search.radius_meters,
            max_results=10,
            search_text="gas station " + quote.address,
        )
        try:
            located, hit = await service.gate.cached(
                "maps:" + lookup.model_dump_json(),
                lambda lookup=lookup: service.maps_web.prices(lookup),
                seconds=90,
                refresh=query.force_refresh,
            )
        except ProviderError as error:
            c.count_error("google_maps_web_station_lookup", error)
            c.warnings.append("Station address lookup stopped: " + str(error))
            return
        c.count("google_maps_web_station_lookup", hit)
        matched = inventory_match(located.inventory, quote.address)
        if matched is not None:
            inventory_by_id[matched.place_id] = matched
            for item in located.stations:
                if item.canonical_id == "google_places:" + matched.place_id:
                    quotes_by_id[(item.source, item.id, item.payment_type)] = item


async def link_gasbuddy_to_maps(service, c: Collection, raw):
    shared = service.shared_cache
    saved = await shared.mappings("gasbuddy_web", [q.id for q in raw.prices]) if shared else {}
    mapped = {f"google_places:{row.place_id}": row for row in c.matching_inventory}
    for quote in raw.prices:
        matched = mapped.get(saved.get(quote.id))
        # Revalidate a persisted link against current provider coordinates.
        if matched is not None and (quote.location is None or distance_meters(quote.location, matched.location) > 75):
            matched = None
        if matched is None:
            matched = site_match(c.matching_inventory, quote)
        if matched is None and quote.location is None:
            c.unlocated.append(quote)
            continue
        c.stations.append(gasbuddy_station(quote, matched))
    c.status("gasbuddy_web", quote_count=sum(s.source == "gasbuddy_web" for s in c.stations))
    c.warnings.append(f"{len(c.unlocated)} GasBuddy quotes lack an unambiguous inventory address match.")


async def merge_google_places(google, c: Collection, raw):
    """One paid Nearby inventory replaces N per-station Text Search calls. No extra price refresh."""
    search = c.search
    c.calls["google_nearby"] += 1
    google_error = None
    try:
        data = await google.nearby_places(
            GooglePriceSearch(
                origin=search.origin, fuel_type=search.fuel_type, radius_meters=search.radius_meters, max_results=20
            )
        )
        google_prices = google.prices_from_places(data, search)
    except ProviderError as error:
        google_error = str(error)
        data, google_prices = {"places": []}, []
        c.warnings.append("Google unavailable; raw GasBuddy quotes remain available without guessed locations.")
    if raw is not None:
        places = {}
        for place in data.get("places", []):
            places.setdefault(place.get("id"), place)
        for quote in raw.prices:
            located = google.locate_from_places(data, quote)
            if located is None:
                if quote.location is not None:
                    c.stations.append(gasbuddy_station(quote))
                else:
                    c.unlocated.append(quote)
                continue
            place_id, point = located
            place = places.get(place_id, {})
            c.stations.append(
                Station(
                    id=quote.id,
                    canonical_id=f"google_places:{place_id}",
                    name=quote.name,
                    location=Point(**point),
                    address=quote.address,
                    price_per_gallon=quote.price_per_gallon,
                    fuel_type=quote.fuel_type,
                    payment_type=quote.payment_type,
                    price_updated_at=quote.price_updated_at,
                    fetched_at=quote.fetched_at,
                    source="gasbuddy_web",
                    membership_required=quote.membership_required,
                    attribution=["GasBuddy", "Google Maps"],
                    rating=place.get("rating"),
                    review_count=place.get("userRatingCount"),
                    rating_source="Google Maps" if place.get("rating") is not None else None,
                    details=google.opening_details(place),
                    **google.opening(place),
                )
            )
        c.status("gasbuddy_web", quote_count=len(c.stations))
        c.warnings.append(f"{len(c.unlocated)} GasBuddy quotes could not be matched to this nearby inventory.")
    # Prefer usable, dated GasBuddy prices. Google fills gaps only;
    # it is not unconditionally mixed into every station's evidence.
    now = datetime.now(UTC)
    usable = {
        st.canonical_id for st in c.stations if ineligible(st, search, now) is None and st.price_updated_at is not None
    }
    supplements = [st for st in google_prices if f"google_places:{st.id}" not in usable]
    c.stations.extend(supplements)
    c.status("google_places", ok=not google_error, quote_count=len(supplements), detail=google_error)


def merge_unlinked_gasbuddy(c: Collection, raw):
    located = [gasbuddy_station(quote) for quote in raw.prices if quote.location is not None]
    c.unlocated = [quote for quote in raw.prices if quote.location is None]
    c.stations.extend(located)
    c.status("gasbuddy_web", quote_count=len(located))
    if c.unlocated:
        c.warnings.append("Some GasBuddy quotes have no coordinates; their location and cost ranking are unavailable.")


def merge_waze(acquisitions, c: Collection):
    c.calls["waze_search"] = 0
    try:
        quotes, hit = acquired(acquisitions, "waze")
    except ProviderError as error:
        c.count_error("waze_search", error)
        c.status("waze", ok=False, detail=str(error))
        return
    metrics = acquisitions.get("_waze_metrics", {})
    c.discovery_metrics.update(metrics)
    c.calls["waze_search"] += metrics.get("waze_searches", int(not hit))
    c.calls["_cache_hits"] = c.calls.get("_cache_hits", 0) + metrics.get("waze_cache_hits", int(hit))
    gasbuddy_sites = [s for s in c.stations if (s.canonical_id or "").startswith("gasbuddy:")]
    # Earlier quotes, Waze ones included, may already prove a membership requirement.
    members = {s.canonical_id: s.membership_required for s in c.stations if s.membership_required}
    for quote in quotes:
        quote = quote.model_copy(update={"details": {**quote.details, "location_source": "waze"}})
        matched = located_inventory_match(c.matching_inventory, quote)
        if matched is None and (site := site_match(gasbuddy_sites, quote)) is not None:
            quote = quote.model_copy(update={"canonical_id": site.canonical_id})
        if matched is not None:
            canonical_id = f"google_places:{matched.place_id}"
            rated = matched.rating is not None
            quote = quote.model_copy(
                update={
                    "canonical_id": canonical_id,
                    "location": matched.location,
                    **merged_opening(quote, matched),
                    "details": {**quote.details, "regional_address": matched.address, "location_source": "google_maps_web"},
                    "rating": matched.rating if rated else quote.rating,
                    "review_count": matched.review_count if rated else quote.review_count,
                    "rating_source": matched.rating_source if rated else quote.rating_source,
                    "membership_required": quote.membership_required or members.get(canonical_id),
                }
            )
        c.stations.append(quote)
        if quote.membership_required:
            members.setdefault(quote.canonical_id, quote.membership_required)
    c.status("waze", quote_count=len(quotes))
    c.warnings.append("Waze payment conditions and numeric octane are unverified.")


async def merge_sources(service, acquisitions, c: Collection, query, sources):
    raw = read_gasbuddy(acquisitions, c) if "gasbuddy" in acquisitions else None
    if "maps" in acquisitions:
        await merge_maps(service, acquisitions, c, raw, query)
        if raw is not None:
            await link_gasbuddy_to_maps(service, c, raw)
    elif service.google is not None and sources is None:
        await merge_google_places(service.google, c, raw)
    elif raw is not None:
        merge_unlinked_gasbuddy(c, raw)
    if "waze" in acquisitions:
        merge_waze(acquisitions, c)
    if sources is None and not any(s.status == "ok" for s in c.statuses):
        # Preserve the actionable deferral code when every configured source
        # failed because no verified US pricing lane was available.
        if c.statuses and all(s.detail == "pricing_egress_unavailable" for s in c.statuses):
            raise ProviderError("pricing_egress_unavailable")
        raise ProviderError("smart_price_sources_unavailable")
