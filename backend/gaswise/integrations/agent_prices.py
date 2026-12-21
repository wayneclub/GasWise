"""Read-only projection of an already acquired GasWise smart-search result."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from gaswise.contracts.common import Model
from gaswise.contracts.smart import SmartResult
from gaswise.domain.pricing.comparison import distance_meters, select_prices

FuelGrade = Literal["regular", "midgrade", "premium", "diesel"]
Payment = Literal["cash", "credit"]


class PriceQuery(Model):
    postal_code: str = Field(pattern=r"^[0-9]{5}$")
    fuel_type: FuelGrade
    payment: Payment
    radius_miles: int = Field(default=5, ge=1, le=20)
    limit: int = Field(default=5, ge=1, le=5)


class PriceQuote(Model):
    station_id: str
    station_name: str
    address: str | None
    fuel_type: FuelGrade
    payment: Payment
    price_per_gallon: str
    currency: Literal["USD"] = "USD"
    unit: Literal["US_gallon"] = "US_gallon"
    source: str
    attribution: list[str]
    reported_at: datetime
    retrieved_at: datetime


class PriceAnswer(Model):
    data_mode: Literal["synthetic_fixture", "live"]
    coverage: Literal["available", "partial", "unavailable", "unsupported_location"]
    result: Literal["matches", "no_exact_matches", "not_checked"]
    quotes: list[PriceQuote] = Field(default_factory=list, max_length=5)


def project_exact_prices(
    result: SmartResult,
    request: PriceQuery,
    *,
    now: datetime,
    allowed_sources: frozenset[str],
    data_mode: Literal["synthetic_fixture", "live"],
) -> PriceAnswer:
    """Reuse station eligibility/identity. Stricter connector constraints are explicit."""

    snapshot = result.snapshot
    if (
        snapshot.query.postal_code != request.postal_code
        or snapshot.query.fuel_type != request.fuel_type
        or snapshot.query.payment_type != request.payment
        or snapshot.query.radius_meters != request.radius_miles * 1609.344
    ):
        raise ValueError("price snapshot does not match the request")

    if snapshot.expires_at <= now:
        return PriceAnswer(data_mode=data_mode, coverage="unavailable", result="not_checked")

    healthy_sources = {
        s.source for s in snapshot.source_statuses
        if s.status == "ok" and s.source in allowed_sources
    }
    if not healthy_sources:
        return PriceAnswer(data_mode=data_mode, coverage="unavailable", result="not_checked")

    query = snapshot.query.model_copy(update={
        "allow_unknown_payment": False,
        "comparison_station_ids": [],
        "memberships": [],
        "credit_cashback_percent": 0,
    })
    eligible = [
        station for station in snapshot.stations
        if station.source in healthy_sources
        and station.price_updated_at is not None
        and distance_meters(query.origin, station.location) <= query.radius_meters
    ]
    selected, _, _ = select_prices(eligible, query, now)
    selected.sort(key=lambda row: (row.station.price_per_gallon, row.key))
    quotes = [
        PriceQuote(
            station_id=row.key, station_name=s.name, address=s.address, fuel_type=s.fuel_type,
            payment=request.payment, price_per_gallon=format(s.price_per_gallon, "f"),
            source=s.source, attribution=s.attribution, reported_at=s.price_updated_at, retrieved_at=s.fetched_at,
        )
        for row in selected[:request.limit]
        if (s := row.station).price_updated_at is not None
    ]
    return PriceAnswer(
        data_mode=data_mode,
        coverage="available" if healthy_sources == allowed_sources else "partial",
        result="matches" if quotes else "no_exact_matches",
        quotes=quotes,
    )
