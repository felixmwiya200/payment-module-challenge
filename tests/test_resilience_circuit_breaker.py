import random
import pytest

from app.core.resilience import (
    CircuitBreaker,
    CircuitBreakerRegistry,
    CircuitOpenError,
    CircuitState,
    compute_backoff_seconds,
)


def test_backoff_calculation_respects_bounds_and_jitter() -> None:
    rng = random.Random(42)
    d0 = compute_backoff_seconds(0, base_delay=2.0, max_delay=30.0, jitter_ratio=0.25, rng=rng)
    d2 = compute_backoff_seconds(2, base_delay=2.0, max_delay=30.0, jitter_ratio=0.25, rng=rng)
    d10 = compute_backoff_seconds(10, base_delay=2.0, max_delay=30.0, jitter_ratio=0.25, rng=rng)
    assert 2.0 <= d0 <= 2.5
    assert 8.0 <= d2 <= 10.0
    assert 30.0 <= d10 <= 30.0


@pytest.mark.asyncio
async def test_circuit_breaker_transitions_closed_open_half_open_and_recovers() -> None:
    now = [100.0]
    cb = CircuitBreaker(
        name="istem_callback",
        failure_threshold=2,
        recovery_timeout_seconds=15.0,
        clock=lambda: now[0],
    )

    async def failing() -> str:
        raise TimeoutError("upstream 504")

    for _ in range(2):
        with pytest.raises(TimeoutError):
            await cb.call(failing)

    assert cb.current_state() == CircuitState.OPEN
    with pytest.raises(CircuitOpenError):
        await cb.call(failing)

    # Advance past recovery timeout -> HALF_OPEN
    now[0] = 116.0
    assert cb.current_state() == CircuitState.HALF_OPEN

    async def healthy() -> str:
        return "ok"

    assert await cb.call(healthy) == "ok"
    assert cb.current_state() == CircuitState.CLOSED
    assert cb.failure_count == 0

    reg = CircuitBreakerRegistry({"istem_callback": cb})
    snap = reg.diagnostics()
    assert snap[0]["name"] == "istem_callback"
    assert snap[0]["state"] == "CLOSED"
