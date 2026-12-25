"""Circuit breaker: stop waiting for an optional outside service while it is down."""

from __future__ import annotations

import time
from collections.abc import Callable


class CircuitBreaker:
    """Opens after `failures` failures in a row, then lets calls through again after a pause.

    After the pause one more failure opens it again; a success closes it.
    """

    def __init__(
        self,
        *,
        failures: int = 3,
        cooldown_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = max(1, failures)
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._failures = 0
        self._open_until = 0.0

    @property
    def is_open(self) -> bool:
        return self._clock() < self._open_until

    def record_success(self) -> None:
        self.reset()

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self._limit:
            self._open_until = self._clock() + self._cooldown

    def reset(self) -> None:
        self._failures = 0
        self._open_until = 0.0
