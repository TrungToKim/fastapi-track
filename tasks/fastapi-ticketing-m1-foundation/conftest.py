"""Test helpers for Ticketly. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. They create a database of their own
(`devtrail_test_<random>`), build it with your migrations (`alembic upgrade head`), empty every
table before each test, and drop the database at the end.
"""

import asyncio
import os
import secrets
import signal
import socket
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

TASK_DIR = Path(__file__).resolve().parent
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
TIME_LIMIT = 30  # seconds per test; every test of the reference solution takes under 5
START_HINT = (
    "Start it with `docker compose up -d --wait` in the repo folder, "
    "or set DATABASE_URL (environment or .env) to a PostgreSQL you can reach."
)
JWT_SECRET = "test-secret-" + "k" * 40
SITE = "https://ticketly.test"
PROBLEM_JSON = "application/problem+json"
PROBLEM_BASE = "https://ticketly.example/problems/"
# Ticketly's problem types (the shared rule set), plus not-ready (503), method-not-allowed (405)
# and server-error (500).
PROBLEM_SLUGS = frozenset(
    "validation seat-not-in-event idempotency-key-reused seats-taken hold-expired hold-released "
    "hold-used not-on-sale not-a-draft already-cancelled seat-exists email-taken buyers-only "
    "organisers-only not-found unauthenticated invalid-token invalid-credentials "
    "invalid-refresh-token forbidden too-many-requests bad-cursor in-past sign-in-to-link "
    "oauth-not-configured too-large unsupported-image not-ready method-not-allowed "
    "server-error".split()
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


def alembic_config(db_url: str) -> Config:
    cfg = Config(str(TASK_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = db_url
    cfg.attributes["configure_logger"] = False
    return cfg


def new_database() -> str:
    name = f"devtrail_test_{secrets.token_hex(4)}"
    try:
        asyncio.run(_admin(f'CREATE DATABASE "{name}"'))
    except (OSError, asyncpg.PostgresError, TimeoutError) as e:
        where = server_url().render_as_string(hide_password=True)
        pytest.fail(f"Can't reach PostgreSQL at {where} ({e}). {START_HINT}", pytrace=False)
    return name


def drop_database(name: str) -> None:
    asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    """A fresh database for this test run, built by your migrations, dropped at the end."""
    name = new_database()
    url = server_url().set(database=name).render_as_string(hide_password=False)
    try:
        command.upgrade(alembic_config(url), "head")
        yield url
    finally:
        drop_database(name)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "time_limit(seconds): a longer limit for one test")


@pytest.fixture(autouse=True)
def time_limit(request: pytest.FixtureRequest) -> Iterator[None]:
    """Stops a test after TIME_LIMIT seconds (or its time_limit marker) instead of letting it hang
    (macOS and Linux only)."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return
    marker = request.node.get_closest_marker("time_limit")
    limit = int(marker.args[0]) if marker else TIME_LIMIT

    def on_alarm(signum: int, frame: object) -> None:
        raise TimeoutError(
            f"The test ran for over {limit} s. A request may be waiting for a lock that "
            "another request holds and never releases, or for a database that never answers."
        )

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(limit)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


async def fetch(db_url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    """Runs SQL on its own connection (not through your app)."""
    conn = await asyncpg.connect(dsn(db_url))
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


def make_settings(db_url: str, **overrides: Any) -> Any:
    """Your Settings with the test values. Values your Settings doesn't have are left out."""
    from app.core.config import Settings

    values: dict[str, Any] = {"database_url": db_url, "jwt_secret": JWT_SECRET, **overrides}
    known = Settings.model_fields
    return Settings(**{k: v for k, v in values.items() if k in known})


@pytest.fixture
async def api(db_url: str) -> AsyncIterator[Any]:
    """The app with its lifespan running."""
    from app.main import create_app

    app = create_app(make_settings(db_url))
    async with app.router.lifespan_context(app):
        yield app


def browser(app: Any, client_ip: str = "127.0.0.1") -> AsyncClient:
    """A new client with its own cookie jar. HTTPS, so Secure cookies are kept and sent.

    Errors your code doesn't handle come back as the 500 a real client would get."""
    transport = ASGITransport(app=app, raise_app_exceptions=False, client=(client_ip, 50000))
    return AsyncClient(transport=transport, base_url=SITE)


@pytest.fixture
async def client(api: Any) -> AsyncIterator[AsyncClient]:
    async with browser(api) as c:
        yield c


def free_port() -> int:
    """A TCP port nothing listens on (connections to it are refused)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def subprocess_env(**values: str) -> dict[str, str]:
    """A clean environment for `python -m app`: no DATABASE_URL etc. from your shell."""
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "SYSTEMROOT", "TMPDIR"}}
    env["PYTHONPATH"] = str(TASK_DIR)
    env["PYTHONUNBUFFERED"] = "1"
    env.update(values)
    return env


PYTHON = sys.executable


def assert_problem(r: Any, status: int) -> dict[str, Any]:
    """An RFC 9457 problem with this status. Returns the body."""
    assert r.status_code == status, f"expected {status}, got {r.status_code}: {r.text}"
    content_type = r.headers.get("content-type", "")
    assert content_type.split(";")[0].strip() == PROBLEM_JSON, (
        f"errors are problem details: Content-Type {PROBLEM_JSON}, got {content_type!r}"
    )
    body = r.json()
    for key in ("type", "title", "status", "detail"):
        assert key in body, f"a problem has {key!r}: {body}"
    assert body["status"] == status, body
    assert isinstance(body["type"], str) and body["type"].startswith(PROBLEM_BASE), (
        f"a problem's type is {PROBLEM_BASE}<slug>, never about:blank: {body}"
    )
    assert body["type"].removeprefix(PROBLEM_BASE) in PROBLEM_SLUGS, (
        f"{body['type']!r} is not one of Ticketly's problem types"
    )
    assert isinstance(body["title"], str) and body["title"], body
    assert isinstance(body["detail"], str), body
    assert "Traceback" not in r.text, "never send a stack trace to the client"
    return body
