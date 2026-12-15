"""Who is fetching upstream prices, and why.

Transports, request budgets and collection logs read these to tell foreground
searches from background work. Set them together with ``acquisition()``.
"""

from contextlib import contextmanager
from contextvars import ContextVar

collection_attempt = ContextVar("collection_attempt", default=None)

collection_egress_key = ContextVar("collection_egress_key", default="foreground")

mandatory_acquisition = ContextVar("mandatory_pricing_acquisition", default=False)

acquisition_purpose = ContextVar("pricing_acquisition_purpose", default="demand")

background_acquisition = ContextVar("background_pricing_acquisition", default=False)

_UNSET = object()


@contextmanager
def acquisition(*, background=_UNSET, purpose=_UNSET, mandatory=_UNSET, egress_key=_UNSET, attempt=_UNSET):
    """Set only the given fields for the block; every one is restored on exit."""
    fields = (
        (background_acquisition, background),
        (acquisition_purpose, purpose),
        (mandatory_acquisition, mandatory),
        (collection_egress_key, egress_key),
        (collection_attempt, attempt),
    )
    tokens = [(var, var.set(value)) for var, value in fields if value is not _UNSET]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)
