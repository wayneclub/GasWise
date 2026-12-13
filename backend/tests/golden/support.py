"""Golden-file helper: default mode compares; GASWISE_UPDATE_GOLDEN=1 rewrites the expected files."""

import json
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

EXPECTED = Path(__file__).parent / "expected"
VOLATILE_KEYS = {"signature", "job_id", "snapshot_id", "key_id", "timings_ms"}


def plain(value):
    """JSON-ready data: models dumped, Decimals as strings, timestamps kept as ISO strings."""
    if isinstance(value, BaseModel):
        return plain(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def normalize(value):
    """Drop wall-clock and signing fields; round ages that drift by microseconds between calls."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in VOLATILE_KEYS or key.endswith("_at"):
                out[key] = "<volatile>" if item is not None else None
            elif key == "price_age_minutes" and item is not None:
                out[key] = round(float(item))
            else:
                out[key] = normalize(item)
        return out
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def assert_golden(name, data, *, volatile=False):
    actual = plain(data)
    if volatile:
        actual = normalize(actual)
    actual = json.loads(json.dumps(actual, sort_keys=True))
    path = EXPECTED / f"{name}.json"
    if os.environ.get("GASWISE_UPDATE_GOLDEN") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n")
        return
    assert path.exists(), f"missing golden {path}; run with GASWISE_UPDATE_GOLDEN=1"
    assert actual == json.loads(path.read_text()), f"golden mismatch: {name} (GASWISE_UPDATE_GOLDEN=1 to accept)"
