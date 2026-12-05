from collections.abc import Callable
from threading import Lock
from time import monotonic
from typing import Literal, TypeVar

State = Literal["closed", "open", "half-open"]
T = TypeVar("T")


class CircuitOpen(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(
        self,
        threshold: int,
        cooldown: float,
        *,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if threshold < 1 or not 0 < cooldown < float("inf"):
            raise ValueError("Circuit breaker requires positive threshold and finite cooldown")
        self.threshold = threshold
        self.cooldown = cooldown
        self.clock = clock
        self._lock = Lock()
        self._failures = 0
        self._retry_at: float | None = None
        self._probing = False
        self._generation = 0

    @property
    def state(self) -> State:
        with self._lock:
            if self._retry_at is None:
                return "closed"
            return "open" if self.clock() < self._retry_at else "half-open"

    def call(self, operation: Callable[[], T]) -> T:
        with self._lock:
            probe = self._retry_at is not None
            if self._retry_at is not None and (self.clock() < self._retry_at or self._probing):
                raise CircuitOpen("Model circuit is open")
            self._probing = probe
            generation = self._generation
        try:
            result = operation()
        except Exception:
            with self._lock:
                if generation == self._generation:
                    self._failures += 1
                    self._probing = False
                    if probe or self._failures >= self.threshold:
                        self._retry_at = self.clock() + self.cooldown
                        self._generation += 1
            raise
        with self._lock:
            if generation == self._generation:
                self._failures = 0
                self._probing = False
                self._retry_at = None
                if probe:
                    self._generation += 1
        return result
