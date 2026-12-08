"""Public offline presentation data. No signed snapshot, visitor origin or credentials."""
from datetime import datetime
from typing import Literal

from pydantic import Field

from gaswise.contracts.common import Model, Point


class OfflineStation(Model):
    key: str
    name: str
    address: str | None = None
    location: Point
    price_per_gallon: str | None = None
    price_updated_at: datetime | None = None
    payment_type: Literal["cash", "credit", "unknown"] | None = None
    membership_required: str | None = None
    total_cost: str | None = None
    extra_travel_minutes: str | None = None
    additional_cost_vs_cheapest: str | None = None
    status: str
    estimated_route: bool = False


class OfflineSearchPack(Model):
    version: Literal[1] = 1
    generated_at: datetime
    expires_at: datetime
    context_id: str
    fuel_type: Literal["regular", "midgrade", "premium", "diesel"]
    gallons: str
    payment_type: Literal["cash", "credit", "cash_or_credit"]
    trip_mode: Literal["round_trip", "on_route"]
    strategy: Literal["cheapest_overall", "fastest_stop", "best_value", "on_my_route"]
    reference_station_name: str | None = None
    stations: list[OfflineStation] = Field(max_length=250)
    index: dict[str, list[str]]
