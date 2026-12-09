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
from app.routers import health


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The engine lives as long as the app: on app.state.engine (the tests look for it there).
        engine = make_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        # TODO: mark the app ready here, and not ready as soon as the shutdown begins.
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Ticketly", lifespan=lifespan)
    app.state.settings = settings
    # TODO: register the problem-details handlers and the request log middleware.
    app.include_router(health.router)
    return app
