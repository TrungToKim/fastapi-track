"""What happens when the container is stopped.

The platform sends SIGTERM, waits a grace period (10 s for Docker and Compose by default), then
sends SIGKILL. Uvicorn has its own SIGTERM handler: it stops accepting connections at once, waits
for in-flight requests (at most `timeout_graceful_shutdown` seconds), then runs the lifespan
shutdown. What it doesn't do is give the load balancer time to notice: a request that arrives just
after SIGTERM is refused.

TODO 1: `install_sigterm_handler(lifecycle, drain_seconds)` puts a handler of yours in front of
Uvicorn's:

- on SIGTERM, set `lifecycle.draining = True` (readiness then answers 503), keep serving, and after
  `drain_seconds` call Uvicorn's handler, which starts its normal graceful shutdown;
- a second SIGTERM while draining calls Uvicorn's handler at once;
- return a function that removes your handler and puts Uvicorn's back.

Call it inside the running event loop (the lifespan): use `asyncio.get_running_loop()`,
`loop.add_signal_handler(...)`, `loop.call_later(...)`, and `signal.getsignal(signal.SIGTERM)` to
find Uvicorn's handler first. Uvicorn's handler takes `(signum, frame)`; pass `None` as the frame.
"""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Lifecycle:
    draining: bool = False


def install_sigterm_handler(lifecycle: Lifecycle, drain_seconds: float) -> Callable[[], None]:
    raise NotImplementedError("TODO 1: install the SIGTERM handler")
