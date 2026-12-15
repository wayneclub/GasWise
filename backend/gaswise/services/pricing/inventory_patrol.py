"""Low-frequency fixed-cell patrol under the existing optional background allowance."""
import asyncio
import json
import logging
import uuid

from gaswise.contracts.sources import MapsWebSearch
from gaswise.domain.pricing.acquisition_context import (
    acquisition,
)
from gaswise.domain.pricing.background_policy import optional_allowance
from gaswise.domain.pricing.cache_port import PatrolStore
from gaswise.infrastructure.observability import job
from gaswise.services.pricing.shared_cache import store_call

logger = logging.getLogger(__name__)


class InventoryPatrol:
    def __init__(self, service, daily_limit=100):
        self.service, self.cache, self.daily_limit = service, service.shared_cache, daily_limit
        self.store: PatrolStore = self.cache.store

    @job("inventory_patrol")
    async def step(self):
        state = await self.cache.budget_state('maps')
        usage = state.get('background_usage', {})
        daily = state.get('daily_limit') or self.daily_limit
        if (state.get('blocked_seconds', 0) or state['background_day_used'] >= daily
                or sum(usage.get(key,0) for key in ('demand','revalidation')) >= optional_allowance(daily)):
            return False
        owner = uuid.uuid4().hex
        job = await store_call(self.store.claim_inventory_patrol(owner))
        if job is None:
            return False
        success = False
        try:
            with acquisition(background=True, purpose='demand'):
                query = MapsWebSearch.model_validate(json.loads(job['descriptor']) if isinstance(job['descriptor'],str) else job['descriptor'])
                async def load():
                    async with self.service.gate.source_slots['maps']:
                        return await self.service.maps_web.prices(query)
                async with asyncio.timeout(60):
                    await self.cache.get('maps','maps:'+query.model_dump_json(),load,wait_refresh=True)
                success = True
                return True
        finally:
            await store_call(self.store.finish_inventory_patrol(job, owner, success))

    async def run(self):
        while True:
            await asyncio.sleep(60)
            try:
                await self.step()
            except Exception:
                logger.warning('Inventory patrol deferred')
