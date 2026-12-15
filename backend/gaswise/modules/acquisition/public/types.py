"""Dependencies made available to background acquisition workers."""

from dataclasses import dataclass
from typing import Protocol

from gaswise.infrastructure.provider_runtime.execution import ProviderExecution
from gaswise.modules.acquisition.domain.demand import DemandCell
from gaswise.modules.acquisition.domain.ports import AcquisitionStore

__all__ = ["AcquisitionPorts", "DemandCell"]


class PriceProvider(Protocol):
    async def prices(self, query): ...


class StationProvider(Protocol):
    async def stations(self, query, *, all_fuels: bool = False): ...


class AcquisitionCache(Protocol):
    @property
    def store(self) -> AcquisitionStore: ...
    async def get(self, source, key, operation, *, wait_refresh=False): ...
    async def budget_state(self, source): ...


@dataclass(frozen=True, slots=True)
class AcquisitionPorts:
    shared_cache: AcquisitionCache
    gate: ProviderExecution
    gasbuddy: PriceProvider | None
    maps_web: PriceProvider | None
    waze: StationProvider | None
