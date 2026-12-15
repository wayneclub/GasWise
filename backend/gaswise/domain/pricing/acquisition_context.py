"""Compatibility imports for the consolidated provider runtime."""

from gaswise.infrastructure.provider_runtime.context import (
    acquisition,
    acquisition_purpose,
    background_acquisition,
    collection_attempt,
    collection_egress_key,
    mandatory_acquisition,
)

__all__ = [
    "acquisition",
    "acquisition_purpose",
    "background_acquisition",
    "collection_attempt",
    "collection_egress_key",
    "mandatory_acquisition",
]
