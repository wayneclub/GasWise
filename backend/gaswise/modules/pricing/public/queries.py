"""Quote and reference data are independent capabilities."""

from typing import Protocol


class FuelQuotePort[Query, Result](Protocol):
    async def prices(self, query: Query) -> Result: ...


class RegionalPricePort[Result](Protocol):
    async def averages(self, state: str) -> Result: ...
