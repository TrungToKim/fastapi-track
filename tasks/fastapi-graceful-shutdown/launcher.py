"""Starts the app the way production does (`app.server.main()`), with one test hook. You don't need
to change this file.

The hook: every `AsyncEngine.dispose()` call appends a line to the file named by
$SHUTDOWN_MARKER, with the time and how many connections were still checked out. That is how the
tests see that the lifespan disposed the engine after the last request.
"""

import os
import time

from sqlalchemy.ext.asyncio import AsyncEngine

_dispose = AsyncEngine.dispose


async def _recording_dispose(self: AsyncEngine, close: bool = True) -> None:
    checked_out = self.sync_engine.pool.checkedout()  # type: ignore[attr-defined]
    await _dispose(self, close)
    with open(os.environ["SHUTDOWN_MARKER"], "a", encoding="utf-8") as f:
        f.write(f"disposed {time.time():.3f} checked_out={checked_out}\n")


AsyncEngine.dispose = _recording_dispose  # type: ignore[method-assign]

from app.server import main  # noqa: E402  (after the hook, so the app sees the patched class)

main()
