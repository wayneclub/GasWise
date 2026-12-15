"""Sanitize delivery of storage errors to callers."""
from collections.abc import Awaitable

from gaswise.shared.errors import ProviderError


async def store_call[T](operation: Awaitable[T]) -> T:
    """Expose provider failures while keeping underlying database diagnostics private."""
    try:
        return await operation
    except ProviderError:
        raise
    except Exception:
        raise ProviderError("shared_pricing_cache_unavailable") from None
