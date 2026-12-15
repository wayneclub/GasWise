"""Catalog lookup independent of the vehicle provider."""

from typing import Protocol

from gaswise.modules.vehicles.domain.fuel_policy import (
    check_vehicle_fuel as check_vehicle_fuel,
)
from gaswise.modules.vehicles.domain.fuel_policy import (
    resolve_fuel_query as resolve_fuel_query,
)


class VehicleCatalogPort[Vehicle, Menu](Protocol):
    async def vehicle(self, vehicle_id: int) -> Vehicle: ...
    async def menu(self, kind: str, **params) -> Menu: ...
