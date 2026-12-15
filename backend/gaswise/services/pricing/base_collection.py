"""Legacy provider DTO bindings for the acquisition module."""
from gaswise.contracts.common import Point
from gaswise.contracts.sources import GasBuddySearch, GooglePriceSearch, MapsWebSearch
from gaswise.domain.pricing.batch_coverage import requested_radii, run_metrics
from gaswise.domain.pricing.collection_bases import BASE_CATALOG, BASES
from gaswise.modules.acquisition.application.base_collection import BaseCollectionWorker, CollectionJob
from gaswise.services.pricing.discovery import shared_viewport


def collection_jobs(service, bases, *, coverage_strategy="legacy", base_radius=10000, max_radius=20000, gasbuddy_max_pages=8):
    jobs = {}
    radii = requested_radii(
        bases, strategy=coverage_strategy, base_radius=base_radius, max_radius=max_radius
    )
    for base in bases:
        centre, radius = shared_viewport(Point(lat=BASES[base][0], lng=BASES[base][1]), radii[base])
        for fuel in ("regular", "premium"):
            for source, provider, query in (
                ("gasbuddy", service.gasbuddy, GasBuddySearch(
                    origin=centre, radius_meters=radius, fuel_type=fuel, max_pages=gasbuddy_max_pages,
                    max_results=160, payment_type="cash_or_credit", include_payment_variants=True)),
                ("maps", service.maps_web, MapsWebSearch(
                    origin=centre, radius_meters=radius, fuel_type=fuel, detail_limit=3 if fuel == "premium" else 0)),
                ("waze", service.waze, GooglePriceSearch(
                    origin=centre, radius_meters=radius, fuel_type=fuel)),
            ):
                if provider is not None and not (
                    (source == "waze" and fuel == "premium")
                    or (source == "maps" and fuel == "regular")
                ):
                    job_fuel = "all" if source in {"waze", "maps"} else fuel
                    job_id = f"{base}:{job_fuel}:{source}"
                    jobs[job_id] = CollectionJob(job_id, base, source, job_fuel, query, provider, radii[base])
    return jobs


class BaseCollection(BaseCollectionWorker):
    """Adapt the fixed public base catalog and existing provider query DTOs."""

    build_jobs = staticmethod(collection_jobs)
    populations = {base["id"]: base["population_2026"] or 0 for base in BASE_CATALOG["bases"]}
    metrics = staticmethod(run_metrics)
    parse_repair = staticmethod(GasBuddySearch.model_validate)
