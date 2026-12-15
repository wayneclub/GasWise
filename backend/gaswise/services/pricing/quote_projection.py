"""Project discovered candidates onto latest evidence without widening the search."""

import json
from datetime import datetime
from time import perf_counter
from typing import Protocol

from gaswise.contracts.common import Station
from gaswise.domain.pricing.alerts import purchase_condition_key
from gaswise.domain.pricing.cache_policy import observation_key, prune_quotes
from gaswise.infrastructure.observability import logger

type QuoteKey = tuple[str, str, str, str, str]
type Lookup = tuple[str, str, str, str, str, str, datetime, str | None]
type Candidate = tuple[dict, str | None, bool]


class QuoteReader(Protocol):
    async def candidates(self, keys: list[Lookup]) -> dict[int, Candidate]: ...


def key(station: Station) -> QuoteKey:
    condition = purchase_condition_key(station.membership_required, station.octane, station.currency, station.unit)
    return station.source, station.id, station.fuel_type, station.payment_type, condition


def lookup(station: Station) -> Lookup:
    terms = key(station)
    observation = observation_key(terms, station.price_per_gallon, station.price_updated_at, station.fetched_at)
    return (*terms, observation, station.fetched_at, station.canonical_id)


def project(stations, rows):
    result = []
    for index, station in enumerate(stations):
        if index not in rows:
            continue
        payload, canonical, _ = rows[index]
        if not prune_quotes([payload]):
            continue
        # Keep location, ratings and opening evidence from inventory. All quote
        # fields come from one row, including the original source timestamps.
        fields = ("source", "id", "fuel_type", "payment_type", "price_per_gallon", "fetched_at")
        evidence = {name: payload[name] for name in fields}
        for name in ("price_updated_at", "membership_required", "octane"):
            evidence[name] = payload.get(name)
        evidence.update(currency=payload.get("currency", "USD"), unit=payload.get("unit", "US_gallon"),
                        canonical_id=canonical or station.canonical_id)
        candidate = Station.model_validate({**station.model_dump(), **evidence})
        if key(candidate) != key(station):
            raise ValueError("Projected quote key mismatch")
        result.append(candidate)
    return result


async def read_candidates(cache, stations):
    keys = [lookup(s) for s in stations]
    rows = await cache.quote_reader.candidates(keys)
    # Newer candidates can coexist with an older cached response. Persist its
    # observation only if history lacks that exact key, time or canonical ID.
    pending = [s for i, s in enumerate(stations) if i not in rows or not rows[i][2]]
    if pending:
        await cache.observe(pending)
        rows = await cache.quote_reader.candidates(keys)
    return project(stations, rows)


def differences(original, projected):
    def values(rows, *names):
        return [tuple(getattr(s, name) for name in names) for s in rows]

    return [reason for reason, fields in {
        "station": ("id", "canonical_id"), "source": ("source",),
        "terms": ("fuel_type", "payment_type", "membership_required", "octane", "currency", "unit"),
        "price": ("price_per_gallon",), "time": ("price_updated_at", "fetched_at"),
    }.items() if values(original, *fields) != values(projected, *fields)]


async def compare_shadow(reader: QuoteReader, snapshot, ranking, rank):
    start = perf_counter()
    reasons = []
    try:
        rows = await reader.candidates([lookup(s) for s in snapshot.stations])
        projected = project(snapshot.stations, rows)
        reasons = differences(snapshot.stations, projected)
        if ranking is not None:
            # Reuse the original routes. Never issue a second provider lookup.
            alternate = snapshot.model_copy(update={"stations": projected}, deep=True)
            other = await rank(alternate, alternate.query)
            if [key(r.station) for r in ranking.results] != [key(r.station) for r in other.results]:
                reasons.append("ranking")
    except Exception:
        # A shadow failure must not disturb the serving path or log private input.
        reasons.append("shadow_error")
    logger.info(json.dumps({"kind": "quotes_shadow", "differences": reasons,
                            "ms": round((perf_counter() - start) * 1000, 2)}))
