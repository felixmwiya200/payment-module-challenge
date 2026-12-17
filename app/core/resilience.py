from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import random
import time
from typing import Any, Awaitable, Callable, TypeVar
from pydantic import BaseModel

T = TypeVar("T")


class CircuitState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitOpenError(RuntimeError):
    """Raised when a circuit breaker is in OPEN state and fast-failing calls."""


class CircuitStatusModel(BaseModel):
    name: str
    state: CircuitState
    failure_count: int
    failure_threshold: int
    recovery_timeout_seconds: float
    last_error: str | None = None
    updated_at: datetime


def compute_backoff_seconds(
    attempt: int,
    *,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    jitter_ratio: float = 0.2,
    rng: random.Random | None = None,
) -> float:
    """Compute bounded exponential backoff with jitter for retry scheduling."""
    safe_attempt = max(0, attempt)
    raw = min(max_delay, base_delay * (2 ** safe_attempt))
    if jitter_ratio <= 0 or raw <= 0:
        return round(max(0.0, raw), 4)
    gen = rng if rng is not None else random
    jitter = gen.uniform(0.0, raw * jitter_ratio)
    return round(min(max_delay, raw + jitter), 4)


@dataclass
class CircuitBreaker:
    """Lightweight async-safe 3-state circuit breaker for external I/O."""

    name: str
    failure_threshold: int = 3
    recovery_timeout_seconds: float = 30.0
    clock: Callable[[], float] = time.monotonic
    non_tripping_exceptions: tuple[type[Exception], ...] = (ValueError,)
    state: CircuitState = CircuitState.CLOSED
    failure_count: int = 0
    opened_at: float | None = None
    last_error: str | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def current_state(self) -> CircuitState:
        if self.state == CircuitState.OPEN and self.opened_at is not None:
            elapsed = self.clock() - self.opened_at
            if elapsed >= self.recovery_timeout_seconds:
                self.state = CircuitState.HALF_OPEN
                self.updated_at = datetime.now(timezone.utc)
        return self.state

    def record_success(self) -> None:
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.opened_at = None
        self.last_error = None
        self.updated_at = datetime.now(timezone.utc)

    def record_failure(self, exc: Exception) -> None:
        self.failure_count += 1
        self.last_error = str(exc)
        self.updated_at = datetime.now(timezone.utc)
        if self.state == CircuitState.HALF_OPEN or self.failure_count >= self.failure_threshold:
            self.state = CircuitState.OPEN
            self.opened_at = self.clock()

    async def call(self, fn: Callable[[], Awaitable[T]]) -> T:
        active = self.current_state()
        if active == CircuitState.OPEN:
            raise CircuitOpenError(f"Circuit '{self.name}' is OPEN due to prior failures")
        try:
            result = await fn()
        except Exception as exc:
            if not isinstance(exc, self.non_tripping_exceptions):
                self.record_failure(exc)
            raise
        self.record_success()
        return result

    def snapshot(self) -> CircuitStatusModel:
        return CircuitStatusModel(
            name=self.name,
            state=self.current_state(),
            failure_count=self.failure_count,
            failure_threshold=self.failure_threshold,
            recovery_timeout_seconds=self.recovery_timeout_seconds,
            last_error=self.last_error,
            updated_at=self.updated_at,
        )


class CircuitBreakerRegistry:
    """Registry of named circuit breakers for I-STEM client and payment adapters."""

    def __init__(self, breakers: dict[str, CircuitBreaker] | None = None) -> None:
        self._breakers: dict[str, CircuitBreaker] = dict(breakers or {})

    def get_or_create(
        self,
        name: str,
        *,
        failure_threshold: int = 3,
        recovery_timeout_seconds: float = 30.0,
    ) -> CircuitBreaker:
        if name not in self._breakers:
            self._breakers[name] = CircuitBreaker(
                name=name,
                failure_threshold=failure_threshold,
                recovery_timeout_seconds=recovery_timeout_seconds,
            )
        return self._breakers[name]

    def diagnostics(self) -> list[dict[str, Any]]:
        return [cb.snapshot().model_dump(mode="json") for cb in self._breakers.values()]
