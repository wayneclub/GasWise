"""Durable public demand is a coarse cell with bounded collection options."""

from typing import Literal

import h3
from pydantic import BaseModel, ConfigDict, Field, field_validator


class DemandCell(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    v: Literal[1]
    cell: str = Field(pattern=r"^[0-9a-f]{15}$")
    radius: int = Field(ge=100, le=50000, multiple_of=100)
    fuel: Literal["regular", "midgrade", "premium", "diesel"]
    pages: int | None = Field(default=None, ge=1, le=10)
    detail: int | None = Field(default=None, ge=0, le=10)
    all_fuels: bool | None = None

    @field_validator("cell")
    @classmethod
    def public_resolution(cls, cell: str) -> str:
        if not h3.is_valid_cell(cell) or h3.get_resolution(cell) != 7:
            raise ValueError("Public demand requires an H3 resolution 7 cell")
        return cell

    @classmethod
    def at(cls, lat: float, lng: float, **options) -> "DemandCell":
        return cls(v=1, cell=h3.latlng_to_cell(lat, lng, 7), **options)

    def center(self) -> tuple[float, float]:
        return h3.cell_to_latlng(self.cell)

    def request_cost(self, source: str) -> int:
        if source == "gasbuddy" and self.pages is not None:
            return 1 + self.pages
        if source == "maps" and self.detail is not None:
            return 1 + self.detail
        if source == "waze" and self.all_fuels is not None:
            return 3
        raise ValueError("Missing public demand options")
