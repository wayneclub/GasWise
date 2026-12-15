"""Runtime admission for one provider operation, independent of the business payload."""

from collections.abc import Awaitable, Callable
from typing import Protocol


class ProviderExecution(Protocol):
    async def execute[T](self, source: str, purpose: str, call: Callable[[], Awaitable[T]]) -> T: ...
