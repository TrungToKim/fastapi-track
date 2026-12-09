"""Builds the Tickets API. You don't need to change this file.

Run it locally (with JWT_SECRET in `.env`, after `uv run alembic -c tasks/<task-id>/alembic.ini
upgrade head`): `uv run uvicorn --factory app.main:create_app --app-dir tasks/<task-id>`
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.core.db import make_engine, make_sessionmaker
from app.core.errors import register_error_handlers
from app.routers import auth, bookings, events


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url, echo=settings.db_echo)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Tickets API", lifespan=lifespan)
    app.state.settings = settings
    register_error_handlers(app)
    app.include_router(auth.router)
    app.include_router(events.router)
    app.include_router(bookings.router)
    return app
