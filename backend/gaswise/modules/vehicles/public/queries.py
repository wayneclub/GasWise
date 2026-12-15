"""Catalog lookup independent of the vehicle provider."""

from typing import Protocol


class VehicleCatalogPort[Vehicle, Menu](Protocol):
    async def vehicle(self, vehicle_id: int) -> Vehicle: ...
    async def menu(self, kind: str, **params) -> Menu: ...
