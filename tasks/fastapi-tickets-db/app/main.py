"""Builds the Tickets API.

TODO 3: write the lifespan. On startup, create the engine from `settings.database_url` (and
`settings.db_echo`) and the session factory, and keep them on `app.state.engine` and
`app.state.sessionmaker`. On shutdown, close every pooled connection.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.routers import bookings, events, venues


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # TODO 3
        yield

    app = FastAPI(title="Tickets API", lifespan=lifespan)
    register_error_handlers(app)
    app.include_router(venues.router)
    app.include_router(events.router)
    app.include_router(bookings.router)
    return app


app = create_app()
