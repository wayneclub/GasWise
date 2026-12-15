"""Immutable signing material loaded once at process startup."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

SNAPSHOT_TTL = timedelta(minutes=10)
ROTATION_WINDOW = SNAPSHOT_TTL + timedelta(minutes=2)


def signing_id(version: int) -> str:
    return f"snapshot-signing-v{version}"


@dataclass(frozen=True)
class SigningKeys:
    current: bytes = field(repr=False)
    version: int = 1
    previous: bytes | None = field(default=None, repr=False)
    previous_until: datetime | None = None
