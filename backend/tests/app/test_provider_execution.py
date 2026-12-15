"""The runtime reuses one gate across foreground work and background refresh."""

import asyncio

import pytest

from gaswise.domain.pricing.acquisition_context import acquisition, acquisition_purpose
from gaswise.infrastructure.provider_runtime.execution import ProviderExecution
from gaswise.infrastructure.provider_runtime.gate import SourceGate
from gaswise.services.pricing.smart import SmartService


async def test_execute_isolates_purpose_and_releases_the_slot_on_cancellation():
    gate = SourceGate()
    runtime: ProviderExecution = gate
    started = asyncio.Event()

    async def task():
        assert acquisition_purpose.get() == "city"
        assert gate.source_slots["gasbuddy"].locked()
        started.set()
        await asyncio.Event().wait()

    first = asyncio.create_task(runtime.execute("gasbuddy", "city", task))
    await asyncio.wait_for(started.wait(), timeout=1)
    assert acquisition_purpose.get() == "demand"
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert not gate.source_slots["gasbuddy"].locked()


async def test_shared_cache_refresh_uses_background_slot_and_preserves_outer_purpose():
    class Cache:
        async def get(self, source, key, operation):
            with acquisition(background=True, purpose="revalidation"):
                return await operation(), False

    gate = SourceGate(Cache())
    smart = SmartService(b"secret", "prices_only", gate=gate)

    async def fetch():
        assert gate.background_gasbuddy_slot.locked()
        assert not gate.source_slots["gasbuddy"].locked()
        return acquisition_purpose.get()

    with acquisition(purpose="city"):
        assert await smart.gate.cached("gasbuddy:public", fetch) == ("revalidation", False)
        assert acquisition_purpose.get() == "city"


async def test_execute_restores_context_when_adapter_raises():
    async def fail():
        assert acquisition_purpose.get() == "hotspot"
        raise ValueError

    with acquisition(purpose="city"), pytest.raises(ValueError):
        try:
            await SourceGate().execute("custom", "hotspot", fail)
        finally:
            assert acquisition_purpose.get() == "city"


async def test_waiting_background_gasbuddy_does_not_occupy_foreground_source_slot():
    from gaswise.domain.pricing.acquisition_context import background_acquisition
    from gaswise.services.pricing.smart import SmartService

    class Cache:
        async def get(self, source, key, operation):
            return await operation(), False

    service = SmartService(b"test-secret", "prices_only", shared_cache=Cache())
    started, release = asyncio.Event(), asyncio.Event()

    async def background():
        started.set()
        await release.wait()
        return []

    async def foreground():
        return ["foreground-completed"]

    token = background_acquisition.set(True)
    task = asyncio.create_task(service.gate.cached("gasbuddy:background", background))
    background_acquisition.reset(token)
    try:
        await asyncio.wait_for(started.wait(), 1)
        assert await asyncio.wait_for(service.gate.cached("gasbuddy:foreground", foreground), 1) == (["foreground-completed"], False)
    finally:
        release.set()
        await task
