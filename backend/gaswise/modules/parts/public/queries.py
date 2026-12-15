"""Catalog lookup and fitment evidence may come from different providers."""

from typing import Protocol

from gaswise.modules.parts.domain.fitment import (
    assess_applications,
    brand_key,
    compact,
    decide_fitment,
    match_mann_rows,
    reconcile_supplied_identity,
    retailer_cross_check,
)

__all__ = [
    "PartsCatalogPort", "FitmentEvidencePort", "assess_applications", "brand_key", "compact",
    "decide_fitment", "match_mann_rows", "reconcile_supplied_identity", "retailer_cross_check",
]


class PartsCatalogPort[Query, Decoder, Plate, Result](Protocol):
    async def search(self, query: Query, decoder: Decoder, plate_provider: Plate | None) -> Result: ...


class FitmentEvidencePort[Query, Decoder, Plate, Result](Protocol):
    async def resolve(self, query: Query, decoder: Decoder, plate_provider: Plate | None) -> Result: ...
