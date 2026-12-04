"""Builds the app. Run it with `uvicorn --factory app.main:create_app`.

TODO 3: the platform's probes don't send an API key. Right now the key check is a global dependency,
so `/healthz` and `/readyz` answer 401 to every probe. Keep the check on the business routes
(`/v1/...`) only, and leave the health routes open.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from app import health
from app.config import Settings
from app.db import make_engine
from app.deps import require_api_key
from app.lifecycle import Lifecycle
from app.routers import events


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()  # type: ignore[call-arg]  (read from the environment)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = make_engine(settings.database_url)
        try:
            yield
        finally:
            await app.state.engine.dispose()

    app = FastAPI(title="Tickets API", lifespan=lifespan, dependencies=[Depends(require_api_key)])
    app.state.settings = settings
    app.state.lifecycle = Lifecycle()
    app.include_router(health.router)
    app.include_router(events.router)
    return app
