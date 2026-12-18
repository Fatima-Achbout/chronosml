"""Token bucket rate limiter with an injectable clock."""
import time
from typing import Callable

_EPSILON = 1e-9


class TokenBucket:
    """Allows `rate` tokens per second with at most `capacity` tokens saved up.

    The bucket starts full. Default capacity is one token: no bursts, an even flow.
    """

    def __init__(self, rate: float, capacity: float = 1.0, clock: Callable[[], float] = time.monotonic):
        if not rate > 0:
            raise ValueError("rate must be greater than 0")
        self.rate = float(rate)
        self.capacity = max(1.0, float(capacity))
        self._clock = clock
        self._tokens = self.capacity
        self._last = clock()

    def _refill(self) -> None:
        now = self._clock()
        elapsed = now - self._last
        self._last = now
        if elapsed > 0:
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)

    def take(self, tokens: float = 1.0) -> float:
        """Consume `tokens` and return 0.0, or return the seconds to wait (nothing consumed)."""
        self._refill()
        if self._tokens + _EPSILON >= tokens:  # tolerate float rounding of the accumulated refill
            self._tokens = max(0.0, self._tokens - tokens)
            return 0.0
        return (tokens - self._tokens) / self.rate

    def acquire(self, sleep: Callable[[float], object], tokens: float = 1.0) -> None:
        """Block (through `sleep`) until `tokens` are available, then consume them."""
        while True:
            wait = self.take(tokens)
            if wait <= 0.0:
                return
            sleep(wait)
