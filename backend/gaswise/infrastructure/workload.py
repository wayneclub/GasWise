"""Admission for a single shared asyncpg pool and its background jobs."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from time import perf_counter

# Defer at job entry and before persisting a provider response. Keep the
# remaining checkouts (including heartbeat and release) on the capacity gate.
background = ContextVar("background_work", default=False)
defer_checkout = ContextVar("defer_background_checkout", default=True)


class PoolAdmission:
    def __init__(self, capacity: int):
        # Leave the majority of the default ten slots available to the API.
        self.background_limit = max(1, min(3, capacity - 1))
        self.slots = asyncio.BoundedSemaphore(self.background_limit)
        self.foreground = self.workers = 0
        self.checked_out = [0, 0]
        self.peak = [0, 0]
        self.last_foreground = float("-inf")

    async def _defer(self):
        # Let a burst of foreground SQL finish without starving maintenance.
        deadline = perf_counter() + 0.05
        while self.foreground or perf_counter() - self.last_foreground < 0.003:
            if perf_counter() >= deadline:
                break
            await asyncio.sleep(0.003)

    @asynccontextmanager
    async def enter(self):
        if background.get():
            if defer_checkout.get():
                defer_checkout.set(False)
                await self._defer()
            async with asyncio.timeout(10):
                await self.slots.acquire()
            try:
                self.workers += 1
                yield
            finally:
                self.workers -= 1
                self.slots.release()
        else:
            self.foreground += 1
            try:
                yield
            finally:
                self.foreground -= 1
                self.last_foreground = perf_counter()
