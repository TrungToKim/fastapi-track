"""What happens when the container is stopped (as in the fastapi-graceful-shutdown task).

TODO 1: `install_sigterm_handler(lifecycle, drain_seconds)`:
- on SIGTERM, set `lifecycle.draining = True`, keep serving, and after `drain_seconds` call
  Uvicorn's own SIGTERM handler (`signal.getsignal(signal.SIGTERM)`, called with
  `(signal.SIGTERM, None)`), which starts its graceful shutdown;
- a second SIGTERM while draining calls Uvicorn's handler at once;
- return a function that removes your handler and puts Uvicorn's back.
Use `loop.add_signal_handler` and `loop.call_later` on `asyncio.get_running_loop()`.
"""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Lifecycle:
    draining: bool = False


def install_sigterm_handler(lifecycle: Lifecycle, drain_seconds: float) -> Callable[[], None]:
    raise NotImplementedError("TODO 1: install the SIGTERM handler")
