"""Builds Ticketly.

Run it: `uv run python -m app` from this folder (see app/__main__.py), or
`uv run uvicorn --factory app.main:create_app --app-dir tasks/<task-id>`.
Tests call `create_app(settings, http_client=...)` and run the lifespan themselves.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.core.db import make_engine, make_sessionmaker
from app.core.errors import register_error_handlers
from app.core.lifecycle import install_sigterm_handler
from app.core.logging import RequestLogMiddleware
from app.core.ratelimit import RateLimiter
from app.core.uploads import MaxBodySizeMiddleware
from app.routers import auth, events, health, images, oauth, orders, venues


def create_app(
    settings: Settings | None = None, http_client: httpx.AsyncClient | None = None
) -> FastAPI:
    """`http_client` talks to the OAuth provider; the tests pass one wired to a fake provider."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        own_http = http_client is None
        app.state.http = http_client or httpx.AsyncClient(timeout=10)
        app.state.ready = True

        def drain() -> None:
            app.state.ready = False  # /readyz says 503 from the first moment of the drain

        remove_handler = install_sigterm_handler(drain, settings.drain_seconds)
        try:
            yield
        finally:
            remove_handler()
            app.state.ready = False
            if own_http:
                await app.state.http.aclose()
            await engine.dispose()

    app = FastAPI(title="Ticketly", lifespan=lifespan)
    app.state.settings = settings
    app.state.ready = False
    app.state.login_limiter = RateLimiter(
        settings.login_rate_limit, settings.login_rate_window_seconds
    )
    register_error_handlers(app)
    app.add_middleware(MaxBodySizeMiddleware, max_bytes=settings.max_image_bytes)
    app.add_middleware(RequestLogMiddleware)  # outermost: it logs the 413s too
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(oauth.router)
    app.include_router(venues.router)
    app.include_router(events.router)
    app.include_router(orders.router)
    app.include_router(images.router)
    return app
