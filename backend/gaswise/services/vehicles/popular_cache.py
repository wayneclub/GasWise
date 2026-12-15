"""Compatibility exports for the V2 module."""

from gaswise.modules.vehicles.application import popular_cache as _impl

POPULAR_VEHICLE_IDS = _impl.POPULAR_VEHICLE_IDS
warm_popular_vehicle_records = _impl.warm_popular_vehicle_records
