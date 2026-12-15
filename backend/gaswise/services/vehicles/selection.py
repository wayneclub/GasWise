"""Compatibility exports for the V2 module."""

from gaswise.modules.vehicles.application import selection as _impl

ALIASES = _impl.ALIASES
BODY_LABELS = _impl.BODY_LABELS
DRIVE_CHOICES = _impl.DRIVE_CHOICES
MODEL_QUERY_PREFIXES = _impl.MODEL_QUERY_PREFIXES
SEPARATE_NAMEPLATE_PREFIXES = _impl.SEPARATE_NAMEPLATE_PREFIXES
UNSUPPORTED_MODEL_PATTERN = _impl.UNSUPPORTED_MODEL_PATTERN
YEAR_PATTERN = _impl.YEAR_PATTERN
Answer = _impl.Answer
VehicleSelector = _impl.VehicleSelector
ask = _impl.ask
body = _impl.body
compact = _impl.compact
fits_constraints = _impl.fits_constraints
is_separate_nameplate = _impl.is_separate_nameplate
make_matches = _impl.make_matches
model_core = _impl.model_core
model_prefixes = _impl.model_prefixes
question = _impl.question
strip_variant_words = _impl.strip_variant_words
unsupported_powertrain_label = _impl.unsupported_powertrain_label
