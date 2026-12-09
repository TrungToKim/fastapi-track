"""Builds the Tickets API. Uvicorn imports `app.main:app`.

TODO 4: fix the lifespan.
- It creates the tables at startup. With three instances, three processes change the schema at once,
  and every instance needs DDL rights. The schema belongs to the migrations, applied once per deploy
  by the `migrate` service (compose.yaml). Remove it.
- Install your SIGTERM handler with `settings.drain_seconds`, keeping `app.state.lifecycle`.
- On shutdown, remove the handler and dispose of the engine (try/finally).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import health
from app.config import Settings
from app.db import make_engine, make_sessionmaker
from app.lifecycle import Lifecycle
from app.models import Base
from app.routers import events


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        conf = settings or Settings()  # type: ignore[call-arg]  (DATABASE_URL is required)
        engine = make_engine(conf.database_url)
        app.state.settings = conf
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.lifecycle = Lifecycle()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield

    app = FastAPI(title="Tickets API", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(events.router)
    return app


app = create_app()
