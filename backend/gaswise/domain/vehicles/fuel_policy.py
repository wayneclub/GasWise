"""Compatibility exports for the V2 module."""

from gaswise.modules.vehicles.domain import fuel_policy as _impl

FUEL_GRADES = _impl.FUEL_GRADES
check_vehicle_fuel = _impl.check_vehicle_fuel
resolve_fuel_query = _impl.resolve_fuel_query
