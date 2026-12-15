"""Transaction scope shared by stores participating in the same write."""

from contextlib import asynccontextmanager
from dataclasses import dataclass

from gaswise.infrastructure.observability import MeasuredPool


@dataclass(frozen=True)
class UnitOfWork:
    pool: MeasuredPool

    @asynccontextmanager
    async def transaction(self):
        # One checkout per operation, including cross-owner writes. No mutable
        # connection on the instance, so concurrent requests cannot share it.
        async with self.pool.acquire() as connection, connection.transaction():
            yield connection
