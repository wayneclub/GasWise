"""Catalog lookup and fitment evidence may come from different providers."""

from typing import Protocol


class PartsCatalogPort[Query, Decoder, Plate, Result](Protocol):
    async def search(self, query: Query, decoder: Decoder, plate_provider: Plate | None) -> Result: ...


class FitmentEvidencePort[Query, Decoder, Plate, Result](Protocol):
    async def resolve(self, query: Query, decoder: Decoder, plate_provider: Plate | None) -> Result: ...
