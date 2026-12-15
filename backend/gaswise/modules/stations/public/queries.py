"""Provider discovery. A station may have no eligible quotes."""

from typing import Protocol


class StationDiscoveryPort[Query, Result](Protocol):
    async def stations(self, query: Query) -> Result: ...
