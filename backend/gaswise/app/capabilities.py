"""Bind the configured provider instances to their supported capabilities."""

from dataclasses import dataclass
from typing import Protocol

from gaswise.contracts.common import Point, Route, Station
from gaswise.contracts.parts import PartsRequest, PartsResult, PartsSearchRequest, PartsSearchResult
from gaswise.contracts.sources import (
    AAASnapshot,
    GasBuddyPrices,
    GasBuddySearch,
    GooglePriceSearch,
    MapsWebPrices,
    MapsWebSearch,
)
from gaswise.contracts.vehicles import VehicleMenu, VehicleProfile
from gaswise.domain.ports import PlateLookup, VinDecoder
from gaswise.infrastructure.provider_runtime.gate import SourceGate
from gaswise.modules.parts.public.queries import FitmentEvidencePort, PartsCatalogPort
from gaswise.modules.pricing.public.queries import FuelQuotePort, RegionalPricePort
from gaswise.modules.stations.public.queries import StationDiscoveryPort
from gaswise.modules.trips.public.queries import RouteProviderPort
from gaswise.modules.vehicles.public.queries import VehicleCatalogPort
from gaswise.providers.google.places import GoogleProvider
from gaswise.services.pricing.shared_cache import SharedPricingCache


class PartsCapabilities(
    PartsCatalogPort[PartsSearchRequest, VinDecoder, PlateLookup, PartsSearchResult],
    FitmentEvidencePort[PartsRequest, VinDecoder, PlateLookup, PartsResult],
    Protocol,
):
    """The current retailer adapter supports both operations."""


class MultiFuelDiscovery(StationDiscoveryPort[GooglePriceSearch, list[Station]], Protocol):
    async def stations(self, query: GooglePriceSearch, *, all_fuels: bool = False) -> list[Station]: ...


@dataclass(frozen=True, slots=True)
class Capabilities:
    gate: SourceGate
    gasbuddy: FuelQuotePort[GasBuddySearch, GasBuddyPrices] | None
    maps_web: FuelQuotePort[MapsWebSearch, MapsWebPrices] | None
    waze: MultiFuelDiscovery | None
    # The legacy merge path also consumes Google-specific place and opening details.
    google: GoogleProvider | None
    router: RouteProviderPort[Point, Route] | None
    vehicles: VehicleCatalogPort[VehicleProfile, VehicleMenu]
    aaa: RegionalPricePort[AAASnapshot]
    parts: PartsCapabilities


def register_capabilities(
    *,
    shared_cache: SharedPricingCache | None,
    gasbuddy: FuelQuotePort[GasBuddySearch, GasBuddyPrices] | None,
    maps_web: FuelQuotePort[MapsWebSearch, MapsWebPrices] | None,
    waze: MultiFuelDiscovery | None,
    google: GoogleProvider | None,
    router: RouteProviderPort[Point, Route] | None,
    vehicles: VehicleCatalogPort[VehicleProfile, VehicleMenu],
    aaa: RegionalPricePort[AAASnapshot],
    parts: PartsCapabilities,
) -> Capabilities:
    return Capabilities(
        gate=SourceGate(shared_cache),
        gasbuddy=gasbuddy,
        maps_web=maps_web,
        waze=waze,
        google=google,
        router=router,
        vehicles=vehicles,
        aaa=aaa,
        parts=parts,
    )
