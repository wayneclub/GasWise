"""Compatibility exports for the V2 module."""

from gaswise.modules.vehicles.application import vin_selection as _impl

BODY_CLASSES = _impl.BODY_CLASSES
VinSelector = _impl.VinSelector
apply_shared_fuel = _impl.apply_shared_fuel
candidate_names = _impl.candidate_names
compatible = _impl.compatible
fuel_status = _impl.fuel_status
model_matches = _impl.model_matches
screen_decoded = _impl.screen_decoded
stop = _impl.stop
