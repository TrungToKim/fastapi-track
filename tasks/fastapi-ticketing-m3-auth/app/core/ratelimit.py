"""A fixed-window rate limit for logins, kept in this process's memory.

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

    def hit(self, key: tuple[str, str]) -> float | None:
        """TODO: count one attempt under `key`. Return None while the key has made at most `limit`
        attempts in the current window, else the seconds until its window ends. Keep memory
        bounded: forget windows that are over."""
        return None


def login_key(request: Request, email: str) -> tuple[str, str]:
    """TODO: what a login attempt is counted under. Think about who could abuse each choice:
    a key anyone can change (a header the client sets), a key that lets anyone lock a victim out,
    a key one office network shares. The README says which key Ticketly uses."""
    raise NotImplementedError


def retry_after(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))
