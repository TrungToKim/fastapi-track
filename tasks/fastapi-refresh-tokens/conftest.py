"""Test helpers for fastapi-refresh-tokens. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. They create a database of their own
(`devtrail_test_<random>`) and drop it at the end, so the data in your `devtrail` database is never
touched.
"""

import asyncio
import hashlib
import secrets
import signal
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient, Response
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
TIME_LIMIT = 20  # seconds per test; every test of the reference solution takes under 2
START_HINT = (
    "Start it with `docker compose up -d --wait` in the repo folder, "
    "or set DATABASE_URL (environment or .env) to a PostgreSQL you can reach."
)
JWT_SECRET = "test-secret-" + "k" * 40
PASSWORD = "correct horse battery"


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
            f"The test ran for over {TIME_LIMIT} s. A transaction may be waiting for a lock that "
            "another request holds and never releases: close every session."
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
    """Empty tables built from the models (Base.metadata) before every test."""
    from app.models import Base

    engine = create_async_engine(db_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
            await conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            await conn.exec_driver_sql("CREATE SCHEMA public")
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


def make_settings(db_url: str, **overrides: Any):
    from app.core.config import Settings

    return Settings(database_url=db_url, jwt_secret=JWT_SECRET, **overrides)


@pytest.fixture
async def api(db_url: str) -> AsyncIterator[Any]:
    """The app with its lifespan running."""
    from app.main import create_app

    app = create_app(make_settings(db_url))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(api) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c:
        yield c


async def fetch(db_url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    """Runs SQL on its own connection (not through your app)."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


async def database_text(db_url: str) -> str:
    """Every row of every table, as JSON text: to prove a value is stored nowhere."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        )
        parts = []
        for t in tables:
            rows = await conn.fetch(f'SELECT row_to_json(x)::text AS j FROM "{t["tablename"]}" x')
            parts.extend(r["j"] for r in rows)
        return "\n".join(parts)
    finally:
        await conn.close()


def sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def signup(client: AsyncClient, email: str = "ana@example.com") -> int:
    r = await client.post("/auth/signup", json={"email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def login(client: AsyncClient, email: str = "ana@example.com") -> dict[str, Any]:
    r = await client.post("/auth/token", data={"username": email, "password": PASSWORD})
    assert r.status_code == 200, f"login: {r.status_code} {r.text}"
    return r.json()


async def refresh(client: AsyncClient, token: str) -> Response:
    return await client.post("/auth/refresh", json={"refresh_token": token})


async def family_rows(db_url: str, token: str) -> list[asyncpg.Record]:
    """Every row in the family of this token, oldest first."""
    return await fetch(
        db_url,
        "SELECT * FROM refresh_tokens WHERE family_id = "
        "(SELECT family_id FROM refresh_tokens WHERE token_hash = $1) ORDER BY id",
        sha256_hex(token),
    )


def error_code(r: Response) -> str | None:
    try:
        return r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None
