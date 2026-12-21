"""Bounded process-local progressive search sessions."""

import asyncio
import secrets
from contextvars import Context
from time import monotonic
from typing import Any

from gaswise.contracts.smart import ProgressiveSearchState, SmartResult, SmartSearch
from gaswise.domain.ports import ProgressiveSearchCapacityExceeded, ProviderError

ACTIVE = {"pending", "partial"}


class ProgressiveSearchManager:
    """Keep a single result per token. Only the event loop mutates job state."""

    def __init__(
        self,
        service: Any = None,
        max_active: int = 8,
        max_jobs: int = 100,
        job_ttl_seconds: float = 300.0,
        slots: asyncio.Semaphore | None = None,
        max_retained_bytes: int = 32 * 1024 * 1024,
    ):
        self.service = service
        self.max_active = max_active
        self.max_jobs = max_jobs
        self.max_retained_bytes = max_retained_bytes
        self.job_ttl_seconds = job_ttl_seconds
        self.slots = slots or asyncio.Semaphore(max_active)
        self.jobs: dict[str, dict] = {}
        self.tasks: set[asyncio.Task] = set()
        self._sweep: asyncio.TimerHandle | None = None
        self._closed = False

    @staticmethod
    def _state(job: dict) -> ProgressiveSearchState:
        return ProgressiveSearchState(**{key: job[key] for key in ProgressiveSearchState.model_fields})

    @property
    def retained_bytes(self) -> int:
        return sum(job.get("_bytes", 0) for job in self.jobs.values())

    def _drop(self, job_id: str) -> None:
        job = self.jobs.pop(job_id)
        if task := job.get("_task"):
            task.cancel()
        if changed := job.get("_changed"):
            changed.set()

    def prune(self) -> None:
        cutoff = monotonic() - self.job_ttl_seconds
        for key in [key for key, job in self.jobs.items() if job["updated_at"] <= cutoff]:
            self._drop(key)

    def _schedule_sweep(self) -> None:
        # One timer for the nearest expiry, even if nobody ever polls again.
        # Don't capture the request context in a long-lived callback.
        if self.jobs and self._sweep is None:
            due = min(job["updated_at"] for job in self.jobs.values()) + self.job_ttl_seconds
            self._sweep = asyncio.get_running_loop().call_later(
                max(0, due - monotonic()), self._expire, context=Context(),
            )

    def _expire(self) -> None:
        self._sweep = None
        self.prune()
        self._schedule_sweep()

    def _evict_terminal(self) -> bool:
        terminal = (job for job in self.jobs.values() if job["status"] not in ACTIVE)
        oldest = min(terminal, key=lambda job: job["updated_at"], default=None)
        if oldest is None:
            return False
        self._drop(oldest["job_id"])
        return True

    def _reserve(self, job: dict, size: int) -> bool:
        # Don't evict unrelated results for a revision that cannot fit even
        # after every terminal result has been removed.
        active = sum(other["_bytes"] for other in self.jobs.values()
                     if other is not job and other["status"] in ACTIVE)
        if active + size > self.max_retained_bytes:
            return False
        while self.retained_bytes - job["_bytes"] + size > self.max_retained_bytes:
            if not self._evict_terminal():
                return False
        return True

    def _update(self, job: dict, status: str, result: SmartResult | None = None, error: str | None = None) -> bool:
        if self.jobs.get(job["job_id"]) is not job or job["status"] not in ACTIVE:
            return False
        size = len(result.model_dump_json().encode()) if result is not None else 0
        if size and not self._reserve(job, size):
            status, result, size, error = "failed", None, 0, "progressive_search_result_too_large"
        job.update(status=status, result=result, error=error, _bytes=size,
                   revision=job["revision"] + 1, updated_at=monotonic())
        job["_changed"].set()
        return status in ACTIVE

    async def start(self, query: SmartSearch, *, supersedes: str | None = None) -> ProgressiveSearchState:
        if supersedes:
            await self.cancel(supersedes)
        self.prune()
        if self._closed or sum(job["status"] in ACTIVE for job in self.jobs.values()) >= self.max_active:
            raise ProgressiveSearchCapacityExceeded()
        if len(self.jobs) >= self.max_jobs and not self._evict_terminal():
            raise ProgressiveSearchCapacityExceeded()
        job_id = secrets.token_urlsafe(24)
        job = {
            "job_id": job_id, "status": "pending", "revision": 0, "completed_sources": [],
            "result": None, "error": None, "updated_at": monotonic(), "_bytes": 0,
            "_changed": asyncio.Event(),
        }
        self.jobs[job_id] = job
        task = asyncio.create_task(self._run_search(job, query))
        job["_task"] = task
        self.tasks.add(task)

        def finished(done):
            self.tasks.discard(done)
            job.pop("_task", None)

        task.add_done_callback(finished)
        self._schedule_sweep()
        return self._state(job)

    async def cancel(self, job_id: str) -> ProgressiveSearchState | None:
        self.prune()
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if job["status"] in ACTIVE:
            self._update(job, "cancelled")
            if task := job.get("_task"):
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        return self._state(job)

    async def poll(self, job_id: str, after_revision: int | None = None,
                   wait_seconds: float = 15) -> ProgressiveSearchState | None:
        self.prune()
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if after_revision is not None and job["revision"] <= after_revision and job["status"] in ACTIVE:
            changed = job["_changed"]
            changed.clear()
            if wait_seconds > 0:
                try:
                    await asyncio.wait_for(changed.wait(), timeout=wait_seconds)
                except TimeoutError:
                    pass
                self.prune()
                if job_id not in self.jobs:
                    return None
        state = self._state(job)
        # Terminal polls retain results for deployed clients using a revision cursor.
        if after_revision is not None and state.revision <= after_revision and state.status in ACTIVE:
            state = state.model_copy(update={"result": None})
        return state

    async def close(self) -> None:
        self._closed = True
        if self._sweep:
            self._sweep.cancel()
            self._sweep = None
        for key in list(self.jobs):
            self._drop(key)
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()

    async def _run_search(self, job: dict, query: SmartSearch) -> None:
        try:
            async with self.slots:
                if self.service is not None and (
                    getattr(self.service, "demo", None) is not None
                    or (query.discover_along_route and query.trip_mode == "on_route"
                        and getattr(self.service, "road_geometry", None) is not None)
                ):
                    result = await self.service.search(query)
                    job["completed_sources"] = [source.source for source in result.snapshot.source_statuses]
                    self._update(job, "complete", result)
                    return
                await self._collect_sources(job, query)
        except asyncio.CancelledError:
            self._update(job, "cancelled")
            raise
        except Exception:
            self._update(job, "failed", error="progressive_search_failed")

    async def _collect_sources(self, job: dict, query: SmartSearch) -> None:
        sources = [
            name for name, provider in (
                ("gasbuddy", self.service.gasbuddy), ("maps", self.service.maps_web), ("waze", self.service.waze),
            ) if provider is not None
        ]

        async def collect_source(source: str):
            try:
                return source, await self.service.collect(query, sources={source})
            except ProviderError:
                return source, None

        tasks = [asyncio.create_task(collect_source(source)) for source in sources]
        results = {}
        pending = set(tasks)
        try:
            while pending:
                # Merge simultaneous arrivals once, in declared order.
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                arrived = False
                for completed in done:
                    source, result = completed.result()
                    job["completed_sources"].append(source)
                    if result is not None:
                        results[source] = result
                        arrived = True
                if arrived:
                    merged = await self.merge_results([results[name] for name in sources if name in results])
                    if not self._update(job, "partial" if pending else "complete", merged):
                        return
                elif pending:
                    job["_changed"].set()
            if job["result"] is None:
                self._update(job, "failed", error="smart_price_sources_unavailable")
            else:
                self._update(job, "complete", job["result"])
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def merge_results(self, results: list[SmartResult]) -> SmartResult:
        # Build on the result that carries routes; a failed source's snapshot has none.
        base = max(results, key=lambda r: (r.snapshot.baseline is not None, len(r.snapshot.routes)))
        snapshot = base.snapshot.model_copy(deep=True)
        snapshot.discovery_metrics = {
            key: value
            for result in results
            for key, value in result.snapshot.discovery_metrics.items()
        }
        stations = {}
        statuses = {}
        inventory = {}
        warnings = []
        unlocated = {}
        upstream_calls = {}
        cache_hits = 0
        for result in results:
            cache_hits += result.cache_hits
            for key, value in result.upstream_calls.items():
                upstream_calls[key] = upstream_calls.get(key, 0) + value
            for station in result.snapshot.stations:
                key = (station.source, station.id, station.payment_type, station.price_per_gallon)
                stations[key] = station
            for status in result.snapshot.source_statuses:
                statuses[status.source] = status
            for item in result.snapshot.inventory:
                inventory[item.place_id] = item
            for warning in result.snapshot.warnings:
                if warning not in warnings:
                    warnings.append(warning)
            for quote in result.snapshot.unlocated_gasbuddy:
                unlocated[quote.id] = quote
        snapshot = snapshot.model_copy(
            update={
                "stations": list(stations.values()),
                "source_statuses": list(statuses.values()),
                "inventory": list(inventory.values()),
                "warnings": warnings,
                "unlocated_gasbuddy": list(unlocated.values()),
            }
        )
        ranking = None
        if self.service is not None and snapshot.baseline is not None:
            ranking = await self.service.rank(snapshot, snapshot.query)
        signature = self.service.sign(snapshot) if self.service is not None else ""
        return SmartResult(
            snapshot=snapshot,
            signature=signature,
            ranking=ranking,
            cache_hits=cache_hits,
            upstream_calls=upstream_calls,
            timings_ms={"total": max(result.timings_ms.get("total", 0) for result in results)},
        )
