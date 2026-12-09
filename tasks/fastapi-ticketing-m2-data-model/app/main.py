"""Builds Ticketly.

Run it: `uv run python -m app` from this folder (see app/__main__.py), or
`uv run uvicorn --factory app.main:create_app --app-dir tasks/<task-id>`.
Tests call `create_app(settings)` and run the lifespan themselves.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.core.db import make_engine, make_sessionmaker
from app.core.errors import register_error_handlers
from app.core.logging import RequestLogMiddleware
from app.routers import events, health, venues


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.ready = True
        try:
            yield
        finally:
            app.state.ready = False  # /readyz says 503 from the first moment of the shutdown
            await engine.dispose()

    app = FastAPI(title="Ticketly", lifespan=lifespan)
    app.state.settings = settings
    app.state.ready = False
    register_error_handlers(app)
    app.add_middleware(RequestLogMiddleware)
    app.include_router(health.router)
    app.include_router(venues.router)
    app.include_router(events.router)
    return app
