"""Builds the Tickets API. You don't need to change this file.

Run it locally (with JWT_SECRET and the OIDC_* values in `.env`):
`uv run uvicorn --factory app.main:create_app --app-dir tasks/fastapi-auth-project`
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.core.db import make_engine, make_sessionmaker
from app.core.errors import register_error_handlers
from app.routers import auth, bookings, events, oidc, venues


def create_app(
    settings: Settings | None = None, http_client: httpx.AsyncClient | None = None
) -> FastAPI:
    """`http_client` is what the app uses to call the OIDC provider. The tests pass one that talks
    to a fake provider; by default it is a real client with a 10 second timeout."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url, echo=settings.db_echo)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        http = http_client or httpx.AsyncClient(timeout=10)
        app.state.http = http
        try:
            yield
        finally:
            if http_client is None:
                await http.aclose()
            await engine.dispose()

    app = FastAPI(title="Tickets API", lifespan=lifespan)
    app.state.settings = settings
    register_error_handlers(app)
    app.include_router(auth.router)
    app.include_router(oidc.router)
    app.include_router(venues.router)
    app.include_router(events.router)
    app.include_router(bookings.router)
    return app
