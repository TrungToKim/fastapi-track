"""What happens when the container is stopped (as in module 10's graceful shutdown).

SIGTERM -> /readyz answers 503 at once -> the app keeps serving for DRAIN_SECONDS, while the load
balancer notices and stops sending traffic -> Uvicorn's own handler: stop accepting, finish the
requests in flight (at most --timeout-graceful-shutdown) -> the lifespan's shutdown disposes of the
engine.
"""

import asyncio
import logging
import signal
from collections.abc import Callable

logger = logging.getLogger("ticketly.lifecycle")


def install_sigterm_handler(
    on_drain: Callable[[], None], drain_seconds: float
) -> Callable[[], None]:
    """Runs `on_drain` at the first SIGTERM and hands over to Uvicorn after `drain_seconds`.
    Returns a function that removes the handler again (call it in the lifespan's shutdown)."""
    loop = asyncio.get_running_loop()
    uvicorn_handler = signal.getsignal(signal.SIGTERM)  # installed by Uvicorn before the lifespan
    draining = False

    def stop_server() -> None:
        if callable(uvicorn_handler):
            uvicorn_handler(signal.SIGTERM, None)

    def on_sigterm() -> None:
        nonlocal draining
        if draining:
            stop_server()  # a second SIGTERM: don't wait for the rest of the drain
            return
        draining = True
        on_drain()
        logger.info("SIGTERM: readiness answers 503; stopping in %.1f s", drain_seconds)
        loop.call_later(drain_seconds, stop_server)

    # add_signal_handler runs the callback inside the event loop, between two steps of other code.
    loop.add_signal_handler(signal.SIGTERM, on_sigterm)

    def remove() -> None:
        loop.remove_signal_handler(signal.SIGTERM)
        if uvicorn_handler is not None:
            signal.signal(signal.SIGTERM, uvicorn_handler)

    return remove
