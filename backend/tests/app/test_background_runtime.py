import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from gaswise.infrastructure.provider_runtime.context import acquisition
from gaswise.infrastructure.provider_runtime.gate import SourceGate
from gaswise.modules.alerts.application.alerts import SmartAlerts
from gaswise.services.pricing.collection_notifications import CollectionNotifications


@pytest.mark.parametrize(("source", "limit", "reserved"), [("maps", 2, 6), ("waze", 1, 1)])
async def test_background_calls_leave_slots_for_interactive_work(source, limit, reserved):
    gate = SourceGate()
    entered = asyncio.Queue()
    release = asyncio.Event()

    async def block():
        await entered.put(True)
        await release.wait()

    async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
        with acquisition(background=True):
            for _ in range(limit + 1):
                tasks.create_task(gate.execute(source, "city", block))
        for _ in range(limit):
            await entered.get()
        assert entered.empty()
        for _ in range(reserved):
            tasks.create_task(gate.execute(source, "demand", block))
        for _ in range(reserved):
            await entered.get()
        release.set()
    assert entered.qsize() == 1


@pytest.mark.parametrize("kind", ["push", "telegram"])
async def test_cancelled_deliveries_release_claim_for_retry(kind):
    started = asyncio.Event()

    async def deliver(*args):
        started.set()
        await asyncio.Event().wait()

    sender = SimpleNamespace(send=deliver)
    store = AsyncMock()
    if kind == "push":
        store.claim_alert_notice.return_value = dict(id=1, lease_owner="owner", subscription_ciphertext=b"x", payload={})
        worker = SmartAlerts(store, Mock(), sender, "key")
    else:
        store.claim_collection_notice.return_value = dict(id=1, kind="failure", payload={"run_id": 9})
        store.collection_run.return_value = dict(
            id=9, source="canary", base="la", fuel="regular", reason=None,
            started_at=None, finished_at=None, http_requests=0,
        )
        worker = CollectionNotifications(store, sender)
    async with asyncio.timeout(2):
        task = asyncio.create_task(worker.step())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    if kind == "push":
        store.finish_alert_notice.assert_awaited_once_with(1, "owner", retry=True)
    else:
        owner = store.claim_collection_notice.await_args.args[0]
        store.finish_collection_notice.assert_awaited_once_with(1, owner, error="service_shutdown", retry_seconds=60)
