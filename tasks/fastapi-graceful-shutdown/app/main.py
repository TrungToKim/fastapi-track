"""Builds the app.

TODO 2: finish the lifespan.
- On startup: keep a `Lifecycle()` on `app.state.lifecycle`, and install your SIGTERM handler with
  `settings.drain_seconds` (lifecycle.py).
- On shutdown (it runs after Uvicorn has finished the in-flight requests): remove the handler and
  `await engine.dispose()`, so every pooled connection is closed cleanly. Use try/finally, so the
  engine is disposed even when something fails.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings, get_settings
from app.db import make_engine, make_sessionmaker
from app.lifecycle import Lifecycle
from app.routes import router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.lifecycle = Lifecycle()
        # TODO 2
        yield

    app = FastAPI(title="Tickets API", lifespan=lifespan)
    app.include_router(router)
    return app
