"""Test helpers for fastapi-tickets-db. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. They create a database of their own
(`devtrail_test_<random>`) and drop it at the end, so the data in your `devtrail` database is never
touched.
"""

import asyncio
import secrets
import signal
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient, Response
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
TIME_LIMIT = 20  # seconds per test; every test of the reference solution takes under 2
START_HINT = (
    "Start it with `docker compose up -d --wait` in the repo folder, "
    "or set DATABASE_URL (environment or .env) to a PostgreSQL you can reach."
)


class _TestEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = DEFAULT_URL


def server_url() -> URL:
    return make_url(_TestEnv().database_url)


def dsn(url: URL | str) -> str:
    """The same URL for asyncpg itself (no "+asyncpg" in the scheme)."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin(statement: str) -> None:
    conn = await asyncpg.connect(dsn(server_url()), timeout=5)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    """A fresh database for this test run, dropped at the end."""
    name = f"devtrail_test_{secrets.token_hex(4)}"
    try:
        asyncio.run(_admin(f'CREATE DATABASE "{name}"'))
    except (OSError, asyncpg.PostgresError, TimeoutError) as e:
        where = server_url().render_as_string(hide_password=True)
        pytest.fail(f"Can't reach PostgreSQL at {where} ({e}). {START_HINT}", pytrace=False)
    try:
        yield server_url().set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(autouse=True)
def time_limit() -> Iterator[None]:
    """Stops a test after TIME_LIMIT seconds instead of letting it hang (macOS and Linux only)."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def on_alarm(signum: int, frame: object) -> None:
        raise TimeoutError(
            f"The test ran for over {TIME_LIMIT} s. Most likely a request is waiting for a pooled "
            "connection that an earlier request never gave back: close every session."
        )

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(TIME_LIMIT)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture(autouse=True)
async def schema(db_url: str, time_limit: None) -> None:
    """Empty tables built from your models (Base.metadata) before every test."""
    try:
        from app.models import Base
    except ImportError as e:
        pytest.fail(f"app.models must export Base: {e}")
    engine = create_async_engine(db_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            # A session an earlier test never closed keeps its transaction (and its locks) open,
            # which would block DROP SCHEMA forever: end those connections first.
            await conn.exec_driver_sql(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
            await conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            await conn.exec_driver_sql("CREATE SCHEMA public")
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


def make_app(db_url: str):
    from app.core.config import Settings
    from app.main import create_app

    return create_app(Settings(database_url=db_url))


@pytest.fixture
async def api(db_url: str) -> AsyncIterator[Any]:
    """The app with its lifespan running (engine created on startup, disposed on shutdown)."""
    app = make_app(db_url)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(api) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c:
        yield c


def app_engine(api) -> AsyncEngine:
    engine = getattr(api.state, "engine", None)
    assert isinstance(engine, AsyncEngine), (
        "The lifespan must keep the AsyncEngine on app.state.engine"
    )
    return engine


async def fetch(db_url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    """Runs SQL on its own connection (not through your app)."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


async def sql_error(db_url: str, query: str, *args: Any) -> str | None:
    """Runs one statement; returns the SQLSTATE of the error it raised, or None when it worked."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        await conn.execute(query, *args)
        return None
    except asyncpg.PostgresError as e:
        return e.sqlstate
    finally:
        await conn.close()


class QueryCounter:
    """Counts the SQL statements an engine sends (SQLAlchemy's before_cursor_execute event)."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.target = engine.sync_engine
        self.statements: list[str] = []

    def _record(self, conn, cursor, statement, parameters, context, executemany) -> None:
        self.statements.append(" ".join(statement.split()))

    def __enter__(self) -> "QueryCounter":
        event.listen(self.target, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *exc: object) -> None:
        event.remove(self.target, "before_cursor_execute", self._record)

    @property
    def count(self) -> int:
        return len(self.statements)

    def report(self) -> str:
        return "\n".join(f"  {i + 1}. {s[:150]}" for i, s in enumerate(self.statements))


VENUE = {"name": "Blue Hall", "city": "Pune", "capacity": 50}


def seats(*labels: str, price: int = 1500) -> list[dict[str, Any]]:
    return [{"label": label, "price_cents": price} for label in labels]


async def make_venue(client: AsyncClient, **overrides: Any) -> int:
    r = await client.post("/venues", json={**VENUE, **overrides})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def make_event(
    client: AsyncClient,
    venue_id: int,
    labels: tuple[str, ...] = ("A1", "A2", "A3"),
    title: str = "Rock Night",
    starts_at: str = "2027-03-01T19:30:00+05:30",
) -> int:
    body = {"title": title, "venue_id": venue_id, "starts_at": starts_at, "seats": seats(*labels)}
    r = await client.post("/events", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def error_code(r: Response) -> str | None:
    try:
        return r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None
