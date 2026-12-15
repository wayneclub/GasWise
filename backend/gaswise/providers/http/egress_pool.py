"""Compatibility imports and default GasBuddy transport factories."""
from gaswise.infrastructure.provider_runtime.egress import (
    LANE_QUARANTINE_SECONDS,
    PooledHTTPClient,
    _selection,
    lane_index,
    quarantine_lane,
    selected_lane,
    time,
)
from gaswise.infrastructure.provider_runtime.egress import PooledGasBuddySession as _PooledGasBuddySession
from gaswise.providers.gasbuddy.http_session import GasBuddyHTTPSession
from gaswise.providers.http.curl_client import CurlHTTPClient

__all__ = [
    "LANE_QUARANTINE_SECONDS", "PooledGasBuddySession", "PooledHTTPClient",
    "_selection", "lane_index", "quarantine_lane", "selected_lane", "time",
]


class PooledGasBuddySession(_PooledGasBuddySession):
    def __init__(self, proxies, *, session_seconds=600, worker_factory=None, health_file=None, quarantine=None):
        super().__init__(
            proxies, worker_factory=worker_factory or GasBuddyHTTPSession, client_factory=CurlHTTPClient,
            session_seconds=session_seconds, health_file=health_file, quarantine=quarantine,
        )
