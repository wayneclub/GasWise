"""Legacy wiring for station inventory while shared geo and DTOs migrate."""

from gaswise.contracts.common import Point
from gaswise.domain.pricing.cache_policy import public_quotes
from gaswise.domain.pricing.comparison import distance_meters
from gaswise.modules.stations.adapters.inventory import (
    StationInventory as Inventory,
)
from gaswise.modules.stations.adapters.inventory import (
    station_attributes,
    station_checked_at,
    station_metadata,
)

__all__ = ["StationInventory", "station_attributes", "station_checked_at", "station_metadata"]


class StationInventory(Inventory):
    def __init__(self, pool):
        super().__init__(pool, public_quotes=public_quotes, parse_point=Point.model_validate,
                         distance_meters=distance_meters)
