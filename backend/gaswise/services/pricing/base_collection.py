"""Persistent fixed public city-base sampling, independent of visitor searches."""

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

from gaswise.contracts.common import Point
from gaswise.contracts.sources import GasBuddySearch, GooglePriceSearch, MapsWebSearch
from gaswise.domain.ports import ProviderError
from gaswise.domain.pricing.acquisition_context import (
    acquisition,
)
from gaswise.domain.pricing.batch_coverage import requested_radii, run_metrics
from gaswise.domain.pricing.cache_port import BaseCollectionStore
from gaswise.domain.pricing.collection_bases import BASE_CATALOG, BASES
from gaswise.domain.pricing.collection_errors import safe_failure_code
from gaswise.infrastructure.observability import current
from gaswise.infrastructure.observability import job as observe_job
from gaswise.services.pricing.discovery import shared_viewport
from gaswise.services.pricing.shared_cache import store_call

logger = logging.getLogger(__name__)


REROUTABLE_FAILURES = frozenset({
    "gasbuddy_http_unavailable",
    "google_maps_web_blocked_or_redirected",
    "google_maps_web_unavailable",
    "waze_upstream_unavailable",
})


@dataclass
class CollectionJob:
    id: str
    base: str
    source: str
    fuel: str
    query: object
    provider: object

    @property
    def request_reserve(self):
        return (1 + getattr(self.query, "max_pages", 1)) if self.source == "gasbuddy" else (3 if self.source == "waze" else 1 + self.query.detail_limit)

    @property
    def raw_key(self):
        namespace = self.source + ":all-fuels-v1:" if self.fuel == "all" else self.source + ":"
        return namespace + self.query.model_dump_json()


def collection_jobs(service, bases, *, coverage_strategy="legacy", base_radius=10000, max_radius=20000, gasbuddy_max_pages=8):
    jobs = {}
    radii = requested_radii(
        bases, strategy=coverage_strategy, base_radius=base_radius, max_radius=max_radius
    )
    for base in bases:
        centre, radius = shared_viewport(Point(lat=BASES[base][0], lng=BASES[base][1]), radii[base])
        for fuel in ("regular", "premium"):
            for source, provider, query in (
                ("gasbuddy", service.gasbuddy, GasBuddySearch(
                    origin=centre, radius_meters=radius, fuel_type=fuel, max_pages=gasbuddy_max_pages,
                    max_results=160, payment_type="cash_or_credit", include_payment_variants=True)),
                ("maps", service.maps_web, MapsWebSearch(
                    origin=centre, radius_meters=radius, fuel_type=fuel, detail_limit=3 if fuel == "premium" else 0)),
                ("waze", service.waze, GooglePriceSearch(
                    origin=centre, radius_meters=radius, fuel_type=fuel)),
            ):
                if provider is not None and not (
                    (source == "waze" and fuel == "premium")
                    or (source == "maps" and fuel == "regular")
                ):
                    job_fuel = "all" if source in {"waze", "maps"} else fuel
                    job_id = f"{base}:{job_fuel}:{source}"
                    jobs[job_id] = CollectionJob(job_id, base, source, job_fuel, query, provider)
    return jobs


class BaseCollection:
    def __init__(self, service, bases, *, interval=86400, limits=None, daily_limit=40, egress_lanes=1,
                 coverage_strategy="legacy", base_radius=10000, max_radius=20000,
                 cycle_request_budget=2300, gasbuddy_max_pages=8):
        self.service = service
        self.cache = service.shared_cache
        self.store: BaseCollectionStore = self.cache.store
        self.coverage_strategy = coverage_strategy
        self.base_radius = base_radius
        self.max_radius = max_radius
        self.gasbuddy_max_pages = gasbuddy_max_pages
        self.jobs = collection_jobs(
            service, bases, coverage_strategy=coverage_strategy,
            base_radius=base_radius, max_radius=max_radius,
            gasbuddy_max_pages=gasbuddy_max_pages,
        )
        reserve = sum(job.request_reserve for job in self.jobs.values())
        if reserve > cycle_request_budget:
            raise ValueError(
                f"Base collection request reserve {reserve} exceeds cycle request reserve budget "
                f"{cycle_request_budget}"
            )
        self.cycle_request_budget = cycle_request_budget
        self.hotspot_request_budget = cycle_request_budget - reserve
        self.interval = interval
        self.limits = limits or {"gasbuddy": 12, "maps": 60, "waze": 20}
        self.daily_limit = daily_limit
        self.egress_lanes = egress_lanes
        self.hotspots_enabled = "la" in bases and service.gasbuddy is not None
        self.hotspot_sync_at = 0.0
        self.worker_progress = {}

    async def initialize(self):
        populations = {base["id"]: base["population_2026"] or 0 for base in BASE_CATALOG["bases"]}
        descriptors = [{"id": job.id, "population_priority": populations[job.base], "base": job.base, "source": job.source,
                        "fuel": job.fuel, "mandatory": job.base == "la",
                        "request_reserve": job.request_reserve, "descriptor": job.query.model_dump(mode="json")}
                       for job in self.jobs.values()]
        await store_call(self.store.configure_base_jobs(descriptors))

    async def pending(self, source):
        return await store_call(self.store.base_jobs_pending(source))

    @observe_job("base_collection")
    async def step(self, source=None):
        if source in (None, "gasbuddy") and self.hotspots_enabled and monotonic() >= self.hotspot_sync_at:
            await store_call(self.store.sync_hotspot_jobs(self.hotspot_request_budget))
            self.hotspot_sync_at = monotonic() + 60
        # Skip exhausted sources without moving their due dates behind newer jobs.
        # Thus older, unvisited bases keep priority across days and restarts.
        available = [name for name in ({source} if source else {job.source for job in self.jobs.values()})
                     if self._can_claim(name, await self.cache.budget_state(name))]
        if not available:
            return False
        owner = uuid.uuid4().hex
        job_id = await store_call(self.store.claim_base_job(owner, available))
        if job_id is None:
            return False
        job, coverage_station_id = await self._resolve_job(job_id)
        if job is None:
            await store_call(self.store.finish_base_job(job_id, owner, 3600, "configuration_changed", 0, 0))
            return False
        completed = False
        interruption = "interrupted"
        attempt = {}
        try:
            purpose = "hotspot" if coverage_station_id else "city"
            with acquisition(attempt=attempt, background=True, purpose=purpose, egress_key=job.id,
                             mandatory=job.base == "la"):
                try:
                    if self._over_budget(job.source, await self.cache.budget_state(job.source)):
                        await store_call(self.store.finish_base_job(
                            job.id, owner, 900, "source_budget_deferred", 0, 0, dict(attempt),
                        ))
                        completed = True
                        return False

                    started = monotonic()
                    try:
                        quotes = await self._fetch(job)
                    finally:
                        if metrics := current.get():
                            metrics.stages["fetch"] = (monotonic() - started) * 1000
                    attempt.update(run_metrics(quotes))
                    attempt["new_canonical_count"] = await store_call(
                        self.store.new_collection_canonical_count(job.id, attempt.pop("station_keys"))
                    )
                    if coverage_station_id and not await store_call(
                        self.store.hotspot_covered(coverage_station_id, job.fuel)
                    ):
                        await store_call(self.store.finish_base_job(
                            job.id, owner, 3600, "coverage_missing",
                            len(quotes), len({quote.id for quote in quotes}), dict(attempt),
                        ))
                        completed = True
                        return False
                    await store_call(self.store.finish_base_job(
                        job.id, owner, 60 if coverage_station_id else self.interval, None,
                        len(quotes), len({quote.id for quote in quotes}), dict(attempt),
                    ))
                    completed = True
                    return True
                except asyncio.CancelledError:
                    # Only service shutdown (e.g. a deploy restart) cancels the collector:
                    # retry soon without counting it as a source failure or alerting.
                    interruption = "service_shutdown"
                    raise
                except Exception as error:
                    if metrics := current.get():
                        metrics.failed(error)
                    delay, reason = self._failure_outcome(job.source, error, attempt)
                    await store_call(self.store.finish_base_job(
                        job.id, owner, delay, reason, 0, 0, dict(attempt),
                    ))
                    completed = True
                    logger.warning("Fixed base collection deferred for %s", job.id)
                    return False
        finally:
            if not completed:
                try:
                    await store_call(self.store.finish_base_job(
                        job.id, owner, 60, interruption, 0, 0, dict(attempt),
                    ))
                except Exception:
                    logger.warning("Fixed base lease release deferred to expiry")

    def _can_claim(self, source, state):
        limit = state.get("daily_limit") or self.daily_limit
        mandatory_due = state.get("mandatory_due", False)
        return bool(
            not state.get("blocked_seconds", 0) and state["background_day_used"] < limit
            and (mandatory_due or state["background_day_used"] < limit - state.get("mandatory_reserved_requests", 0))
            and (mandatory_due or not state.get("background_pacing_seconds", 0))
            and not self._over_window(source, state)
        )

    def _over_window(self, source, state):
        return (state["used"] >= max(1, self.limits[source] // 2)
                or state.get("background_used", 0) >= max(1, self.limits[source] // 5))

    def _over_budget(self, source, state):
        """Re-checked after claiming: the budget may have moved while the job waited."""
        return bool(state.get("blocked_seconds", 0)
                    or state["background_day_used"] >= (state.get("daily_limit") or self.daily_limit)
                    or self._over_window(source, state))

    async def _resolve_job(self, job_id):
        """A configured job, or a hotspot repair job rebuilt from its stored descriptor."""
        job = self.jobs.get(job_id)
        if job is not None or not self.hotspots_enabled:
            return job, None
        repair = await store_call(self.store.hotspot_job(job_id))
        if not repair:
            return None, None
        descriptor = repair["descriptor"]
        if isinstance(descriptor, str):
            descriptor = json.loads(descriptor)
        job = CollectionJob(job_id, repair["base"], "gasbuddy", repair["fuel"],
                            GasBuddySearch.model_validate(descriptor), self.service.gasbuddy)
        return job, repair["coverage_station_id"]

    async def _fetch(self, job):
        gate = self.service.gate

        async def load():
            slot = gate.background_gasbuddy_slot if job.source == "gasbuddy" else gate.source_slots[job.source]
            async with slot:
                if job.source == "waze":
                    return await job.provider.stations(job.query, all_fuels=True)
                return await job.provider.prices(job.query)

        result, _ = await self.cache.get(job.source, job.raw_key, load, wait_refresh=True)
        if job.source == "waze":
            return result
        return result.prices if job.source == "gasbuddy" else result.all_prices or result.stations

    def _failure_outcome(self, source, error, attempt):
        """(retry delay, recorded reason). Local budget/lane limits retry soon and are not failures."""
        # Deliberately exclude transport messages, query data and secrets.
        reason = str(error)
        local_reasons = {f"{source}_{suffix}" for suffix in (
            "mandatory_budget_reserved", "background_daily_budget_exhausted", "background_budget_exhausted",
            "request_budget_exhausted", "background_wait_exhausted")}
        # An operator-side lane outage is not a provider failure: retry soon
        # instead of backing the job off for an hour.
        local_reasons.add("pricing_egress_unavailable")
        deferred = isinstance(error, ProviderError) and reason in local_reasons
        if deferred:
            return 60, reason
        attempt["failure_code"] = safe_failure_code(error)
        # The pool quarantined the failed exit, so a pooled deployment can
        # retry promptly on another lane; a single exit keeps the long backoff.
        rerouted = reason in REROUTABLE_FAILURES and self.egress_lanes > 1
        return (60 if rerouted else 3600), "collection_failed"

    async def status(self):
        base_radii = {
            job.base: job.query.radius_meters
            for job in self.jobs.values()
        }
        capacity = {}
        for source in sorted({job.source for job in self.jobs.values()}):
            state = await self.cache.budget_state(source)
            daily = state.get("daily_limit") or self.daily_limit
            reserve = sum(job.request_reserve for job in self.jobs.values() if job.source == source)
            city_share = daily - daily // 5
            capacity[source] = {
                "daily_http_limit": daily, "optional_http_ceiling": daily // 5,
                "city_cycle_request_reserve": reserve,
                "city_capacity_ratio": round(reserve / max(1, city_share), 3),
                "reserved_cost_cycle_seconds": max(self.interval, (reserve * 86400 + city_share - 1) // max(1, city_share)),
                "forecast_excludes_hotspots_and_retries": True,
                "daily_target_fundable_at_reserved_cost": reserve <= city_share,
            }
        return {"enabled": True, "interval_seconds": self.interval,
                "capacity": capacity,
                "hotspot_request_reserve_budget": self.hotspot_request_budget if self.hotspots_enabled else 0,
                "hotspot_daily_coverage": await store_call(self.store.hotspot_status()) if self.hotspots_enabled else None,
                "radius_meters": self.base_radius, "coverage": "partial",
                "base_count": len({job.base for job in self.jobs.values()}),
                "total_jobs": len(self.jobs), "schedule": "weighted_rotation",
                "workers": "one_per_source", "worker_progress": dict(self.worker_progress),
                "progress": await store_call(self.store.batch_progress()),
                "coverage_plan": {
                    "strategy": self.coverage_strategy,
                    "rollback_strategy": "legacy",
                    "max_radius_meters": self.max_radius,
                    "request_reserve": sum(job.request_reserve for job in self.jobs.values()),
                    "cycle_request_budget": self.cycle_request_budget,
                    "expanded_bases": sorted(
                        base for base, radius in base_radii.items() if radius > self.base_radius + 1000
                    ),
                },
                "mandatory_bases": ["la"] if any(job.base == "la" for job in self.jobs.values()) else [],
                "score_policy": {"population_log_weight": 10, "overdue_hour_weight": 2, "never_sampled_bonus": 30},
                "mandatory_target_seconds": self.interval,
                "egress_pool": {"lanes": self.egress_lanes, "selection": "stable_job_hash",
                                "shared_source_budgets": True, "independent_users": False},
                "jobs": await store_call(self.store.base_job_status())}

    async def run(self):
        async with asyncio.TaskGroup() as group:
            for source in sorted({job.source for job in self.jobs.values()}):
                group.create_task(self._run_source(source))

    async def _run_source(self, source):
        while True:
            self.worker_progress[source] = {"checked_at": datetime.now(UTC), "active": True}
            try:
                progressed = await self.step(source)
            except Exception:
                logger.warning("Fixed base collection database unavailable")
                progressed = False
            finally:
                self.worker_progress[source].update(active=False, finished_at=datetime.now(UTC))
            await asyncio.sleep(10 if progressed else 60)
