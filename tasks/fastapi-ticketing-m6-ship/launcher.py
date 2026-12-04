"""Runs Uvicorn with the arguments of your Dockerfile's CMD, plus two test hooks. You don't need to
change this file.

    python launcher.py app.main:create_app --factory --host 127.0.0.1 \\
        --timeout-graceful-shutdown 5 --port 8123

- every `AsyncEngine.dispose()` call appends a line to the file named by $SHUTDOWN_MARKER;
- `GET /__test/sleep?seconds=2` holds a database connection that long (`pg_sleep`), so the test has
  a request in flight to stop the server in the middle of.
"""

import os
import sys
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_dispose = AsyncEngine.dispose


async def _recording_dispose(self: AsyncEngine, close: bool = True) -> None:
    checked_out = self.sync_engine.pool.checkedout()  # type: ignore[attr-defined]
    await _dispose(self, close)
    with open(os.environ["SHUTDOWN_MARKER"], "a", encoding="utf-8") as f:
        f.write(f"disposed {time.time():.3f} checked_out={checked_out}\n")


AsyncEngine.dispose = _recording_dispose  # type: ignore[method-assign]

import uvicorn.main  # noqa: E402
from fastapi import Request  # noqa: E402

import app.main  # noqa: E402  (the module Uvicorn imports the factory from: the same object)

_create_app = app.main.create_app


def _create_app_with_hooks(*args: Any, **kwargs: Any) -> Any:
    application = _create_app(*args, **kwargs)

    @application.get("/__test/sleep", include_in_schema=False)
    async def _sleep(request: Request, seconds: float = 1.0) -> dict[str, float]:
        async with request.app.state.sessionmaker() as session:
            await session.execute(text("SELECT pg_sleep(:s)"), {"s": seconds})
        return {"slept": seconds}

    return application


app.main.create_app = _create_app_with_hooks  # type: ignore[assignment]
uvicorn.main.main(args=sys.argv[1:])
