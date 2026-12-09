"""A fixed-window rate limit for logins, kept in this process's memory.

The key is (normalised email, client address):
- per email only, anyone could lock a victim out by failing logins with their email;
- per address only, one office or mobile network behind a single address would share one budget;
- the address is the connection's (`request.client.host`), never X-Forwarded-For, which any client
  can set. Behind a proxy you trust, Uvicorn's `--proxy-headers` and `--forwarded-allow-ips` turn
  the proxy's header into `request.client` for you.

One process only: with several instances, each has its own counts. A shared store (Redis) fixes
that; the scale phase of the course covers it.
"""

import math
import time
from collections.abc import Callable

from fastapi import Request


class RateLimiter:
    def __init__(
        self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.clock = clock
        self._windows: dict[tuple[str, str], tuple[float, int]] = {}

    def hit(self, key: tuple[str, str]) -> float | None:
        """Counts one attempt. Returns None when allowed, else the seconds until the next window."""
        now = self.clock()
        start, count = self._windows.get(key, (now, 0))
        if now - start >= self.window:
            start, count = now, 0
        if count >= self.limit:
            return max(start + self.window - now, 0.0)
        self._windows[key] = (start, count + 1)
        if len(self._windows) > 100_000:  # forget windows that are over, so memory stays bounded
            self._windows = {k: v for k, v in self._windows.items() if now - v[0] < self.window}
        return None


def login_key(request: Request, email: str) -> tuple[str, str]:
    """(normalised email, client address): what a login attempt is counted under."""
    client = request.client.host if request.client else "unknown"
    return email.strip().lower(), client


def retry_after(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))
