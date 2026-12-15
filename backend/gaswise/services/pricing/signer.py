"""Canonical snapshot serialization, signing and expiration verification."""

import hmac
import json
import math
from datetime import UTC, datetime

from gaswise.contracts.smart import SmartSnapshot
from gaswise.domain.ports import InvalidSnapshotSignatureError, SnapshotExpiredError
from gaswise.shared.signing import SigningKeys, signing_id


def canonical(value):
    """JSON-number-agnostic form: browsers re-serialize 3.0 as 3 and reorder integer-like keys."""
    if isinstance(value, dict):
        return {key: canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [canonical(item) for item in value]
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def snapshot_bytes(snapshot: SmartSnapshot) -> bytes:
    payload = canonical(snapshot.model_dump(mode="json"))
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


class SnapshotSigner:
    """Signs client-held price snapshots and validates signatures against tampering and expiration."""

    def __init__(self, secret: bytes | SigningKeys):
        self.keys = secret if isinstance(secret, SigningKeys) else SigningKeys(secret)

    def sign(self, snapshot: SmartSnapshot) -> str:
        """Bind the issuing generation to the signed payload, including on reissue."""
        snapshot.key_id = signing_id(self.keys.version)
        return hmac.digest(self.keys.current, snapshot_bytes(snapshot), "sha256").hex()

    def verify(self, snapshot: SmartSnapshot, signature: str) -> None:
        now = datetime.now(UTC)
        # Pre-rotation payloads omitted key_id entirely. Only v1 may verify those bytes.
        key_id = snapshot.key_id or signing_id(1)
        if key_id == signing_id(self.keys.version):
            key = self.keys.current
        elif (key_id == signing_id(self.keys.version - 1) and self.keys.previous is not None
              and self.keys.previous_until is not None and now < self.keys.previous_until):
            key = self.keys.previous
        else:
            raise InvalidSnapshotSignatureError()
        expected = hmac.digest(key, snapshot_bytes(snapshot), "sha256").hex()
        if not signature.isascii() or not hmac.compare_digest(signature, expected):
            raise InvalidSnapshotSignatureError()
        if now >= snapshot.expires_at:
            raise SnapshotExpiredError()
