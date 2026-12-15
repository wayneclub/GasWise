"""Restart-safe warming for public queries requested in the last fourteen days."""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from time import monotonic

from gaswise.infrastructure.observability import current, job
from gaswise.infrastructure.provider_runtime.context import acquisition, background_acquisition
from gaswise.modules.acquisition.domain.demand import DemandCell
from gaswise.modules.acquisition.public.types import AcquisitionPorts
from gaswise.shared.background_policy import optional_allowance, warming_interval
from gaswise.shared.collection_errors import safe_failure_code
from gaswise.shared.errors import ProviderError
from gaswise.shared.store import store_call

logger = logging.getLogger(__name__)


@dataclass
class SourcePace:
    failures: int = 0
    not_before: float = 0
    loads: int = 0
    errors: int = 0
    deferred: int = 0


class DemandQueryRefreshWorker:
    def __init__(self, service: AcquisitionPorts, *, interval=900, limits=None, daily_limit=100, clock=monotonic):
        self.ports = service
        self.cache = service.shared_cache
        self.store = self.cache.store
        self.interval = interval
        self.limits = limits or {"gasbuddy": 12, "maps": 60, "waze": 20}
        self.daily_limit = daily_limit
        self.clock = clock
        self.paces = {source: SourcePace() for source in self.limits}

    async def observe(self, source, raw_key):
        if background_acquisition.get():
            return
        cell = self.decode(source, raw_key)
        if cell is None:
            return
        try:
            await store_call(self.store.observe_warm_query(
                self.cache_key(raw_key), source, cell.model_dump_json(exclude_none=True), self.interval,
                cell.request_cost(source),
            ))
        except Exception:
            logger.warning("Public pricing demand registration unavailable for %s", source)

    def provider(self, source):
        return {"gasbuddy": self.ports.gasbuddy, "maps": self.ports.maps_web,
                "waze": self.ports.waze}.get(source)

    @job("demand_refresh")
    async def step(self, only_source=None):
        available = []
        now = self.clock()
        for source, pace in self.paces.items():
            if (only_source is not None and source != only_source) or self.provider(source) is None or pace.not_before > now:
                continue
            state = await self.cache.budget_state(source)
            allowance = optional_allowance(state.get("daily_limit") or self.daily_limit)
            usage = state.get("background_usage", {})
            if (sum(usage.get(name, 0) for name in ("demand", "revalidation")) >= allowance
                    or state.get("blocked_seconds", 0)
                    or state["used"] >= max(1, self.limits[source] // 2)
                    or state.get("background_used", 0) >= max(1, self.limits[source] // 5)
                    or state.get("background_day_used", 0) >= max(0,
                        (state.get("daily_limit") or self.daily_limit) - state.get("mandatory_reserved_requests", 0))):
                pace.deferred += 1
                continue
            available.append(source)
        if not available:
            return False
        owner = uuid.uuid4().hex
        job = await store_call(self.store.claim_warm_query(owner, available))
        if job is None:
            return False
        source = job["source"]
        pace = self.paces[source]
        error = None
        daily, cost, delay = self.daily_limit, job.get("request_cost", 1), self.interval
        try:
            with acquisition(background=True, purpose="demand"):
                try:
                    plan = await store_call(self.store.warming_plan(source))
                    daily = (await self.cache.budget_state(source)).get("daily_limit") or self.daily_limit
                    delay = warming_interval(self.interval, cost, plan["request_cost"], daily)
                    cell = DemandCell.model_validate_json(job["descriptor"])
                    query, public_query = self.rebuild(source, cell)
                    if self.cache_key(public_query) != job["key"] or cell.request_cost(source) != cost:
                        raise ValueError("Inconsistent public demand descriptor")

                    async def fetch():
                        provider = self.provider(source)
                        if source == "waze" and cell.all_fuels:
                            return await provider.stations(query, all_fuels=True)
                        return await (provider.stations(query) if source == "waze" else provider.prices(query))

                    async def load():
                        value = await self.ports.gate.execute(source, "demand", fetch)
                        pace.loads += 1
                        return value

                    # Bounded below the five-minute job lease. The shared cache also owns
                    # its cross-process source lease and renews it during upstream I/O.
                    async with asyncio.timeout(180):
                        await self.cache.get(source, public_query, load, wait_refresh=True)
                except asyncio.CancelledError:
                    error, delay = "service_shutdown", 60
                    raise
                except Exception as caught:
                    if metrics := current.get():
                        metrics.failed(caught)
                    if isinstance(caught, ProviderError) and any(str(caught).endswith(suffix) for suffix in (
                            "budget_exhausted", "budget_reserved", "refresh_pending")):
                        error, delay = "source_budget_deferred", 60
                        return False
                    error = safe_failure_code(caught)
                    delay = min(21600, self.interval * 2 ** min(5, pace.failures + 1))
        finally:
            # Finishing a background job deliberately does not touch request time
            # or retention. Only a new foreground observation renews those.
            accepted = await store_call(self.store.finish_warm_query(
                job["key"], owner, delay, error, generation=job["lease_generation"],
            ))
        if not accepted:
            return False
        if error is None:
            pace.failures = max(0, pace.failures - 1)
            pace.not_before = self.clock() + max(60, 86400 * cost / max(1, optional_allowance(daily)))
        else:
            pace.failures = min(5, pace.failures + 1)
            pace.errors += 1
            pace.not_before = self.clock() + delay
            logger.warning("Demand pricing refresh deferred for %s", source)
        return True

    async def status(self):
        counts = await store_call(self.store.warm_query_status())
        sources = {}
        for source, pace in self.paces.items():
            state = await self.cache.budget_state(source)
            plan = await store_call(self.store.warming_plan(source))
            daily = state.get("daily_limit") or self.daily_limit
            sources[source] = {
                **state,
                "optional_http_ceiling": optional_allowance(daily),
                "planned_interval_seconds": warming_interval(self.interval, 1, plan["request_cost"], daily),
                "minute_limit": self.limits[source],
                "warming_plan": plan,
                "backoff_seconds": max(0, round(pace.not_before - self.clock())),
                "completed_loads": pace.loads, "errors": pace.errors, "deferred": pace.deferred,
            }
        return {"enabled": True, "mode": "persistent_demand", "retention_days": 14,
                "minimum_observations": 1, "warming_demand_window_hours": 24, "registered_queries": counts["active"],
                "hot_queries": counts["hot"], "due_queries": counts["due"],
                "expired_queries": counts["expired"], "warmed_queries": counts["warmed"],
                "minimum_interval_seconds": self.interval, "sources": sources}

    async def run(self):
        async with asyncio.TaskGroup() as group:
            for source in self.paces:
                if self.provider(source) is not None:
                    group.create_task(self._run_source(source))

    async def _run_source(self, source):
        while True:
            await asyncio.sleep(60)
            try:
                await self.step(source)
            except Exception:
                logger.warning("Demand pricing scheduler unavailable; retrying next minute")
