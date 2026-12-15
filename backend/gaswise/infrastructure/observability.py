"""Request-local counters. Only fixed fields and numeric measurements reach logs."""

import asyncio
import json
import logging
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from time import perf_counter
from uuid import uuid4

from gaswise.infrastructure.workload import PoolAdmission, background, defer_checkout

STAGES = {"discovery", "routes", "aaa_averages", "routes_and_averages", "ranking", "fetch", "step", "total"}
KINDS = {"request", "base_collection", "inventory_patrol", "demand_refresh", "alerts", "collection_notifications",
         "refresh", "maintenance", "loop"}
logger = logging.getLogger("gaswise.metrics")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())


@dataclass
class Metrics:
    kind: str
    id: str = field(default_factory=lambda: uuid4().hex, init=False)
    cache: Counter = field(default_factory=Counter)
    stages: dict = field(default_factory=dict)
    queries: int = 0
    providers: int = 0
    db_ms: float = 0
    pool_ms: float = 0
    status: int = 0
    error: str | None = None
    idle: bool = False

    def failed(self, exc):
        self.error = type(exc).__name__

    def render(self):
        # Never serialize the ASGI scope, SQL, user data, arbitrary dimensions or error text.
        return json.dumps({
            "kind": self.kind if self.kind in KINDS else "other",
            "request_id" if self.kind == "request" else "job_id": self.id,
            "status": self.status, "error": self.error,
            "db_ms": round(self.db_ms, 2), "pool_ms": round(self.pool_ms, 2),
            "queries": self.queries, "providers": self.providers,
            "cache": {key: self.cache[key] for key in ("hit", "miss", "stale")},
            "stages_ms": {k: round(v, 2) for k, v in self.stages.items() if k in STAGES},
        }, separators=(",", ":"))


current: ContextVar[Metrics | None] = ContextVar("metrics", default=None)


@contextmanager
def measure(kind):
    metrics = Metrics(kind)
    token = current.set(metrics)
    start = perf_counter()
    try:
        yield metrics
    except BaseException as exc:
        metrics.failed(exc)
        raise
    finally:
        current.reset(token)
        metrics.stages["total"] = (perf_counter() - start) * 1000
        # Keep actual runs and failures. Sample empty polling cycles at 1/256.
        if kind in KINDS and (not metrics.idle or metrics.error or metrics.id.endswith("00")):
            logger.info(metrics.render())


def job(kind):
    def decorate(func):
        @wraps(func)
        async def observed(*args, **kwargs):
            lane = background.set(True)
            initial = defer_checkout.set(True)
            try:
                return await run(*args, **kwargs)
            finally:
                defer_checkout.reset(initial)
                background.reset(lane)

        async def run(*args, **kwargs):
            with measure(kind) as metrics:
                start = perf_counter()
                try:
                    result = await func(*args, **kwargs)
                    metrics.idle = result is False and not metrics.providers and not metrics.cache and not metrics.stages
                    return result
                finally:
                    metrics.stages["step"] = (perf_counter() - start) * 1000
        return observed
    return decorate


def cache_event(state):
    if metrics := current.get():
        metrics.cache[state] += 1


def provider_call():
    if metrics := current.get():
        metrics.providers += 1


class RequestMetrics:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        with measure("request") as metrics:
            async def respond(message):
                if message["type"] == "http.response.start":
                    metrics.status = message["status"]
                    message.setdefault("headers", []).append((b"x-request-id", metrics.id.encode()))
                await send(message)
            await self.app(scope, receive, respond)


async def sample_lag(interval=30):
    while True:
        start = perf_counter()
        await asyncio.sleep(interval)
        logger.info(json.dumps({"kind": "loop", "lag_ms": round((perf_counter() - start - interval) * 1000, 2)}))


class MeasuredConnection:
    def __init__(self, connection):
        self.connection = connection

    def __getattr__(self, name):
        method = getattr(self.connection, name)
        if name not in {"execute", "executemany", "fetch", "fetchval", "fetchrow"}:
            return method

        async def timed(*args, **kwargs):
            metrics = current.get()
            start = perf_counter()
            try:
                return await method(*args, **kwargs)
            finally:
                if metrics:
                    metrics.queries += 1
                    metrics.db_ms += (perf_counter() - start) * 1000
        return timed


class MeasuredPool:
    """Measure queueing separately even for asyncpg's single-statement shortcuts."""

    def __init__(self, pool):
        self.pool = pool
        self.admission = PoolAdmission(pool.get_max_size())

    @asynccontextmanager
    async def acquire(self, **kwargs):
        start = perf_counter()
        kwargs.setdefault("timeout", 10)
        async with self.admission.enter(), self.pool.acquire(**kwargs) as connection:
            if metrics := current.get():
                metrics.pool_ms += (perf_counter() - start) * 1000
            lane = int(background.get())
            self.admission.checked_out[lane] += 1
            self.admission.peak[lane] = max(self.admission.peak[lane], self.admission.checked_out[lane])
            try:
                yield MeasuredConnection(connection)
            finally:
                self.admission.checked_out[lane] -= 1

    def __getattr__(self, name):
        if name not in {"execute", "executemany", "fetch", "fetchval", "fetchrow"}:
            return getattr(self.pool, name)

        async def query(*args, **kwargs):
            async with self.acquire() as connection:
                return await getattr(connection, name)(*args, **kwargs)
        return query
