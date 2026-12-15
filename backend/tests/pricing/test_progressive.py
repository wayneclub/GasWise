import asyncio
from time import monotonic
from unittest.mock import MagicMock

import pytest

from gaswise.contracts.common import Point
from gaswise.contracts.smart import SmartSearch
from gaswise.domain.ports import ProgressiveSearchCapacityExceeded
from gaswise.services.pricing.progressive import ProgressiveSearchManager


@pytest.mark.asyncio
async def test_progressive_manager_job_lifecycle():
    service = MagicMock()
    service.demo = None
    service.gasbuddy = None
    service.maps_web = None
    service.waze = None
    service.sign.return_value = "dummy-sig"

    manager = ProgressiveSearchManager(service, max_active=2, max_jobs=5, job_ttl_seconds=10.0)

    query = SmartSearch(origin=Point(lat=34.0, lng=-118.0))
    state = await manager.start(query)

    assert state.status == "pending"
    assert state.revision == 0
    assert state.job_id in manager.jobs

    polled = await manager.poll(state.job_id)
    assert polled is not None
    assert polled.job_id == state.job_id

    # Wait for background task to complete
    await asyncio.gather(*manager.tasks)
    polled = await manager.poll(state.job_id)
    assert polled.status == "complete" or polled.status == "failed"

    await manager.close()
    assert len(manager.tasks) == 0
    assert len(manager.jobs) == 0


@pytest.mark.asyncio
async def test_progressive_manager_capacity_exceeded():
    service = MagicMock()
    manager = ProgressiveSearchManager(service, max_active=1)

    # Fake an active job
    manager.jobs["active_1"] = {
        "job_id": "active_1",
        "status": "pending",
        "revision": 0,
        "completed_sources": [],
        "result": None,
        "error": None,
        "updated_at": monotonic(),
    }

    query = SmartSearch(origin=Point(lat=34.0, lng=-118.0))
    with pytest.raises(ProgressiveSearchCapacityExceeded):
        await manager.start(query)


@pytest.mark.asyncio
async def test_progressive_manager_prunes_stale_jobs():
    service = MagicMock()
    manager = ProgressiveSearchManager(service, job_ttl_seconds=50.0)

    # Insert a stale job
    manager.jobs["stale_job"] = {
        "job_id": "stale_job",
        "status": "complete",
        "revision": 1,
        "completed_sources": ["gasbuddy"],
        "result": None,
        "error": None,
        "updated_at": monotonic() - 100.0,
    }

    manager.prune()
    assert "stale_job" not in manager.jobs


@pytest.mark.asyncio
async def test_sources_finishing_together_are_ranked_once_in_declared_order():
    release = asyncio.Event()
    service = MagicMock()
    service.demo = None
    service.gasbuddy = service.maps_web = service.waze = object()

    async def collect(query, sources):
        await release.wait()
        return next(iter(sources))

    service.collect = collect
    manager = ProgressiveSearchManager(service)
    merges = []

    async def merge(results):
        merges.append(list(results))
        return MagicMock()

    manager.merge_results = merge
    await manager.start(SmartSearch(origin=Point(lat=34.0, lng=-118.0)))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(*manager.tasks)
    assert merges == [["gasbuddy", "maps", "waze"]]
    await manager.close()


async def test_cancel_wakes_waiters_and_stops_all_acquisition_before_reusing_capacity():
    service = MagicMock(demo=None, gasbuddy=object(), maps_web=object(), waze=None)
    started = asyncio.Event()
    running = set()

    async def collect(query, sources):
        source, = sources
        running.add(source)
        if len(running) == 2:
            started.set()
        try:
            await asyncio.Event().wait()
        finally:
            running.remove(source)

    service.collect = collect
    manager = ProgressiveSearchManager(service, max_active=1)
    query = SmartSearch(origin=Point(lat=34, lng=-118))
    try:
        first = await manager.start(query)
        await asyncio.wait_for(started.wait(), timeout=1)
        poll = asyncio.create_task(manager.poll(first.job_id, after_revision=0))
        await asyncio.sleep(0)
        assert await manager.cancel("unknown") is None
        with pytest.raises(ProgressiveSearchCapacityExceeded):
            await manager.start(query, supersedes="unknown")
        assert len(running) == 2
        replacement = await manager.start(query, supersedes=first.job_id)
        assert not running
        cancelled = await asyncio.wait_for(poll, timeout=1)
        assert cancelled.status == "cancelled" and cancelled.revision == 1 and cancelled.result is None
        assert await manager.cancel(first.job_id) == cancelled
        await manager.cancel(replacement.job_id)
        assert not manager.tasks and not running
    finally:
        await manager.close()


async def test_timer_expires_unpolled_jobs_and_releases_capacity():
    service = MagicMock(demo=object())
    stopped = asyncio.Event()

    async def search(query):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    service.search = search
    manager = ProgressiveSearchManager(service, job_ttl_seconds=0.05)
    try:
        job = await manager.start(SmartSearch(origin=Point(lat=34, lng=-118)))
        await asyncio.wait_for(stopped.wait(), timeout=2)
        assert not manager.jobs and await manager.poll(job.job_id) is None
    finally:
        await manager.close()


async def test_shutdown_wakes_long_poll_and_cancels_work():
    manager = ProgressiveSearchManager(slots=asyncio.Semaphore(0))
    job = await manager.start(SmartSearch(origin=Point(lat=34, lng=-118)))
    waiting = asyncio.create_task(manager.poll(job.job_id, after_revision=0))
    await asyncio.sleep(0)
    await manager.close()
    assert await asyncio.wait_for(waiting, timeout=1) is None
    assert not manager.tasks and not manager.jobs


async def test_retention_counts_utf8_bytes_and_evicts_oldest_terminal_first():
    from datetime import UTC, datetime, timedelta
    from unittest.mock import AsyncMock

    from gaswise.contracts.smart import SmartResult, SmartSnapshot

    query = SmartSearch(origin=Point(lat=34, lng=-118))
    now = datetime.now(UTC)
    result = SmartResult(
        snapshot=SmartSnapshot(query=query, collected_at=now, expires_at=now + timedelta(minutes=5),
                               stations=[], source_statuses=[], warnings=["價格"]),
        signature="a" * 64, upstream_calls={},
    )
    size = len(result.model_dump_json().encode())
    service = MagicMock(demo=object(), search=AsyncMock(return_value=result))
    manager = ProgressiveSearchManager(service, max_retained_bytes=size * 2, max_jobs=3)
    try:
        async def complete():
            job = await manager.start(query)
            await asyncio.gather(*manager.tasks)
            return job.job_id

        first, second, third = await complete(), await complete(), await complete()
        assert manager.retained_bytes == 2 * size
        assert await manager.poll(first) is None
        assert (await manager.cancel(second)).status == "complete"
        assert (await manager.poll(third)).result == result
        service.search.return_value = result.model_copy(update={"signature": "b" * (size * 3)})
        oversized = await complete()
        failed = await manager.poll(oversized)
        assert failed.status == "failed" and failed.error == "progressive_search_result_too_large"
        assert failed.result is None and manager.retained_bytes == 2 * size
        await complete()
        assert len(manager.jobs) == 3 and await manager.poll(second) is None
    finally:
        await manager.close()
    assert manager.retained_bytes == 0


def test_http_cancel_and_supersede_require_job_token_and_preserve_snapshot_format():
    from fastapi.testclient import TestClient

    from gaswise.app.settings import Settings
    from gaswise.main import create_app
    from tests.support.smart import CountingProvider

    class SlowProvider(CountingProvider):
        async def stations(self, query, *, all_fuels=False):
            if query.origin.lat == 34:
                await asyncio.Event().wait()
            return await super().stations(query)

    jobs = "/v1/smart/search-jobs"
    body = {"origin": {"lat": 34, "lng": -118}, "calculate_routes": True}
    with TestClient(create_app(Settings(mode="demo", api_token="secret"), SlowProvider())) as client:
        assert client.post(f"{jobs}/cancel", json={"job_id": "x" * 32}).status_code == 401
        client.headers["Authorization"] = "Bearer secret"
        assert client.post(f"{jobs}/cancel", json={"job_id": "x" * 32}).status_code == 404
        assert client.post(f"{jobs}/cancel", json={"job_id": "bad"}).status_code == 422
        first = client.post(f"{jobs}/start", json=body).json()["job_id"]
        assert client.post(f"{jobs}/cancel", json={"job_id": first}).json()["status"] == "cancelled"
        second = client.post(f"{jobs}/start", json=body).json()["job_id"]
        last = client.post(f"{jobs}/start", json={
            **body, "origin": {"lat": 35, "lng": -118}, "supersedes": second,
        }).json()["job_id"]
        assert client.post(f"{jobs}/poll", json={"job_id": second}).json()["status"] == "cancelled"
        completed = client.post(f"{jobs}/poll", json={"job_id": last})
        assert completed.json()["status"] == "complete"
        assert second not in completed.text and "supersedes" not in completed.text
        result = completed.json()["result"]
        rerank = client.post("/v1/smart/rerank", json={
            "snapshot": result["snapshot"], "signature": result["signature"], "options": {},
        })
        assert rerank.status_code == 200
