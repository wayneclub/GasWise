"""Compatibility imports for the consolidated provider runtime."""

from gaswise.infrastructure.provider_runtime.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerRegistry,
    CircuitState,
)

__all__ = [
    "CircuitBreaker",
    "CircuitBreakerRegistry",
    "CircuitState",
]
