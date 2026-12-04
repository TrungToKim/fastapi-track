"""What happens when the container is stopped (as in module 10's graceful shutdown).

SIGTERM -> /readyz answers 503 at once -> the app keeps serving for DRAIN_SECONDS, while the load
balancer notices and stops sending traffic -> Uvicorn's own handler: stop accepting, finish the
requests in flight (at most --timeout-graceful-shutdown) -> the lifespan's shutdown disposes of the
engine.
"""

from collections.abc import Callable


def install_sigterm_handler(
    on_drain: Callable[[], None], drain_seconds: float
) -> Callable[[], None]:
    """TODO (as in fastapi-graceful-shutdown): at the first SIGTERM call `on_drain()` (it makes
    /readyz answer 503), keep serving for `drain_seconds`, then call the handler Uvicorn installed
    (`signal.getsignal(signal.SIGTERM)`, read before you replace it) so Uvicorn shuts down. A second
    SIGTERM hands over at once. Use `loop.add_signal_handler`. Return a function that removes your
    handler and puts Uvicorn's back (the lifespan calls it at shutdown)."""

    def remove() -> None:
        pass

    return remove
