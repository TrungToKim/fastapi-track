"""Test helpers for fastapi-health-checks. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. They create a database of their own
(`devtrail_test_<random>`) and drop it at the end.

Besides the real database they use two broken ones: a closed port (connection refused at once) and
a "black hole" that accepts the TCP connection and then never answers (a hung server).
"""

import asyncio
import secrets
import signal
import socket
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine

DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
API_KEY = "test-api-key-0123456789"
DB_PASSWORD = "hunter2-db-password"
TIME_LIMIT = 30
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
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin(statement: str) -> None:
    conn = await asyncpg.connect(dsn(server_url()), timeout=5)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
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
        raise TimeoutError(f"The test ran for over {TIME_LIMIT} s.")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(TIME_LIMIT)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def closed_port_url() -> str:
    """A URL nothing listens on: connecting fails at once."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"postgresql+asyncpg://tickets:{DB_PASSWORD}@127.0.0.1:{port}/tickets"


@pytest.fixture
def black_hole_url() -> Iterator[str]:
    """A server that accepts TCP connections and never answers: asyncpg waits for it."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(64)
    try:
        yield f"postgresql+asyncpg://tickets:{DB_PASSWORD}@127.0.0.1:{s.getsockname()[1]}/tickets"
    finally:
        s.close()


def make_app(database_url: str, **settings: Any):
    from app.config import Settings
    from app.main import create_app

    return create_app(Settings(database_url=database_url, api_key=API_KEY, **settings))


class Running:
    """The app with its lifespan running, and an HTTP client for it."""

    def __init__(self, app: Any, client: AsyncClient) -> None:
        self.app = app
        self.client = client

    @property
    def engine(self) -> AsyncEngine:
        engine = getattr(self.app.state, "engine", None)
        assert isinstance(engine, AsyncEngine), "the lifespan keeps the engine on app.state.engine"
        return engine


@pytest.fixture
async def running() -> AsyncIterator[Any]:
    """running(url, **settings) starts an app; every app started is shut down at the end."""
    stack: list[Any] = []

    async def start(database_url: str, **settings: Any) -> Running:
        app = make_app(database_url, **settings)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        stack.append((lifespan, client))
        return Running(app, client)

    yield start
    for lifespan, client in reversed(stack):
        await client.aclose()
        await lifespan.__aexit__(None, None, None)


class QueryCounter:
    """Counts the SQL statements an engine sends, and the connections it opens."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.target = engine.sync_engine
        self.statements: list[str] = []
        self.connects = 0

    def _record(self, conn, cursor, statement, parameters, context, executemany) -> None:
        self.statements.append(" ".join(statement.split()))

    def _connect(self, dbapi_conn, record, proxy) -> None:
        self.connects += 1

    def __enter__(self) -> "QueryCounter":
        event.listen(self.target, "before_cursor_execute", self._record)
        event.listen(self.target.pool, "checkout", self._connect)
        return self

    def __exit__(self, *exc: object) -> None:
        event.remove(self.target, "before_cursor_execute", self._record)
        event.remove(self.target.pool, "checkout", self._connect)
