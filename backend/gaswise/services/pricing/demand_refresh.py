"""Legacy provider DTO bindings for the acquisition module."""
import hashlib

from gaswise.contracts.common import Point
from gaswise.contracts.sources import GasBuddySearch, GooglePriceSearch, MapsWebSearch
from gaswise.modules.acquisition.application.demand_refresh import DemandQueryRefreshWorker
from gaswise.modules.acquisition.public.types import DemandCell

QUERY_MODELS = {"gasbuddy": GasBuddySearch, "maps": MapsWebSearch, "waze": GooglePriceSearch}


def rebuild_query(source: str, cell: DemandCell):
    """Only approved provider options can survive a scheduler restart."""
    lat, lng = cell.center()
    origin = Point(lat=lat, lng=lng)
    if source == "gasbuddy":
        query = GasBuddySearch(
            origin=origin, radius_meters=cell.radius, fuel_type=cell.fuel, max_pages=cell.pages,
            payment_type="cash_or_credit", include_payment_variants=True, max_results=100,
        )
    elif source == "maps":
        query = MapsWebSearch(
            origin=origin, radius_meters=cell.radius, fuel_type=cell.fuel, detail_limit=cell.detail,
        )
    elif source == "waze":
        query = GooglePriceSearch(origin=origin, radius_meters=cell.radius, fuel_type=cell.fuel)
    else:
        raise ValueError("Unknown demand source")
    prefix = "waze:all-fuels-v1:" if source == "waze" and cell.all_fuels else source + ":"
    return query, prefix + query.model_dump_json()


def public_demand(source: str, raw_key: str) -> DemandCell | None:
    """Only warm keys reproducible from a public cell. Never store the original query."""
    if source not in QUERY_MODELS or len(raw_key) > 16384 or not raw_key.startswith(source + ":"):
        return None
    all_fuels = source == "waze" and raw_key.startswith("waze:all-fuels-v1:")
    prefix = "waze:all-fuels-v1:" if all_fuels else source + ":"
    try:
        query = QUERY_MODELS[source].model_validate_json(raw_key.removeprefix(prefix))
    except ValueError:
        # Pydantic errors may include submitted coordinates and unknown fields.
        raise ValueError("Invalid public demand query") from None
    radius = query.radius_meters
    if not query.origin or not radius or radius > 50000 or radius % 100:
        return None
    cell = DemandCell.at(
        query.origin.lat, query.origin.lng, radius=int(radius), fuel=query.fuel_type,
        pages=query.max_pages if source == "gasbuddy" else None,
        detail=query.detail_limit if source == "maps" else None,
        all_fuels=all_fuels if source == "waze" else None,
    )
    # Address/text searches, finer expansion tiles and unsnapped polar or very
    # large searches stay foreground-only. A different key would warm the wrong cache.
    _, rebuilt = rebuild_query(source, cell)
    return cell if rebuilt == raw_key else None


def demand_descriptor(source: str, raw_key: str) -> str | None:
    cell = public_demand(source, raw_key)
    return cell.model_dump_json(exclude_none=True) if cell else None


def cache_key(public_query: str) -> str:
    return hashlib.sha256(("pricing-v1:" + public_query).encode()).hexdigest()


class DemandQueryRefresh(DemandQueryRefreshWorker):
    """Translate provider DTOs to validated cell descriptors and back."""

    decode = staticmethod(public_demand)
    rebuild = staticmethod(rebuild_query)
    cache_key = staticmethod(cache_key)
