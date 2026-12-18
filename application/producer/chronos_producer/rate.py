"""Token bucket rate limiter with an injectable clock."""
import csv
import math
import time
from typing import Callable, Optional, Sequence, Tuple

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


class ScheduleError(Exception):
    """The rate schedule file is missing, unreadable or invalid. The message never echoes cell values."""


class RateSchedule:
    """Step function offset_seconds -> events per second (ADR-0017).

    The rate of a row applies from its offset until the next row's offset; the last rate holds
    afterwards. Before the first offset (when it is above 0) `base_rate` applies.
    """

    def __init__(self, points: Sequence[Tuple[float, float]]):
        if not points:
            raise ScheduleError("rate schedule has no rows")
        last = None
        for offset, rate in points:
            if not (math.isfinite(offset) and offset >= 0):
                raise ScheduleError("offset_seconds must be a finite number >= 0")
            if not (math.isfinite(rate) and rate > 0):
                raise ScheduleError("rate must be a finite number greater than 0")
            if last is not None and offset <= last:
                raise ScheduleError("offset_seconds must be strictly increasing")
            last = offset
        self.points = [(float(o), float(r)) for o, r in points]

    def rate_at(self, elapsed: float, base_rate: float) -> float:
        rate = base_rate
        for offset, value in self.points:
            if offset <= elapsed:
                rate = value
            else:
                break
        return rate

    def next_change(self, elapsed: float) -> Optional[float]:
        """Seconds until the next rate change, or None after the last one."""
        for offset, _ in self.points:
            if offset > elapsed:
                return offset - elapsed
        return None


def load_schedule(path: str) -> RateSchedule:
    """Read a CSV with the header `offset_seconds,rate`."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if header is None or [h.strip() for h in header] != ["offset_seconds", "rate"]:
                raise ScheduleError("rate schedule header must be: offset_seconds,rate")
            points = []
            for number, cells in enumerate(reader, start=2):
                if not cells:
                    continue
                try:
                    if len(cells) != 2:
                        raise ValueError
                    points.append((float(cells[0]), float(cells[1])))
                except ValueError:
                    raise ScheduleError("rate schedule line %d is not two numbers" % number)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ScheduleError("rate schedule is not readable: %s" % type(exc).__name__)
    return RateSchedule(points)


class ScheduledBucket:
    """TokenBucket whose rate follows a RateSchedule, measured from construction time."""

    def __init__(self, schedule: RateSchedule, base_rate: float, clock: Callable[[], float] = time.monotonic):
        self.schedule = schedule
        self.base_rate = float(base_rate)
        self._clock = clock
        self._start = clock()
        self._bucket = TokenBucket(self.current_rate(), clock=clock)

    def elapsed(self) -> float:
        return self._clock() - self._start

    def current_rate(self) -> float:
        return self.schedule.rate_at(self.elapsed(), self.base_rate)

    def acquire(self, sleep: Callable[[float], object], tokens: float = 1.0) -> None:
        """Like TokenBucket.acquire, but never sleeps past the next rate change."""
        while True:
            self._bucket.rate = self.current_rate()
            wait = self._bucket.take(tokens)
            if wait <= 0.0:
                return
            change = self.schedule.next_change(self.elapsed())
            if change is not None and change < wait:
                wait = change + _EPSILON
            sleep(wait)
