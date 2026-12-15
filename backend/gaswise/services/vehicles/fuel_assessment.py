"""Compatibility exports for the V2 module."""

from gaswise.modules.vehicles.application import fuel_assessment as _impl

CATALOG_GRADES = _impl.CATALOG_GRADES
HERTZ_GRADES = _impl.HERTZ_GRADES
apply_hertz_listing = _impl.apply_hertz_listing
assess_fuel = _impl.assess_fuel
octane_target = _impl.octane_target
