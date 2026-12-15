"""Legacy provider DTO bindings for the acquisition module."""
from gaswise.contracts.sources import MapsWebSearch
from gaswise.modules.acquisition.application.inventory_patrol import InventoryPatrolWorker


class InventoryPatrol(InventoryPatrolWorker):
    parse_query = staticmethod(MapsWebSearch.model_validate)
