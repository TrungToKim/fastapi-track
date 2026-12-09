"""Test helpers for fastapi-alembic-migrations. You don't need to change this file.

The tests need PostgreSQL: run `docker compose up -d --wait` in the repo folder (port 5434), or
point DATABASE_URL (environment or `.env`) at another server. Every test gets a new, empty database
(`devtrail_test_<random>`), runs your migrations on it with Alembic's Python API, and drops it at
the end. Your `devtrail` database is never touched.
"""

import asyncio
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from alembic.config import Config
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

TASK_DIR = Path(__file__).resolve().parent
DEFAULT_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
BASE = "0001_initial"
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


async def _admin(server: URL, statement: str) -> None:
    conn = await asyncpg.connect(dsn(server), timeout=5)
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A new, empty database. DATABASE_URL points at it while the test runs, so migrations/env.py
    uses it.
    """
    server = server_url()  # read before DATABASE_URL is changed below
    name = f"devtrail_test_{secrets.token_hex(4)}"
    try:
        asyncio.run(_admin(server, f'CREATE DATABASE "{name}"'))
    except (OSError, asyncpg.PostgresError, TimeoutError) as e:
        where = server.render_as_string(hide_password=True)
        pytest.fail(f"Can't reach PostgreSQL at {where} ({e}). {START_HINT}", pytrace=False)
    url = server.set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    try:
        yield url
    finally:
        asyncio.run(_admin(server, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def cfg() -> Config:
    """The task's alembic.ini, without its logging setup (pytest captures the output)."""
    config = Config(str(TASK_DIR / "alembic.ini"))
    config.attributes["configure_logger"] = False
    return config


def fetch(url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    async def go() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn(url))
        try:
            return await conn.fetch(query, *args)
        finally:
            await conn.close()

    return asyncio.run(go())


def execute(url: str, script: str) -> None:
    async def go() -> None:
        conn = await asyncpg.connect(dsn(url))
        try:
            await conn.execute(script)
        finally:
            await conn.close()

    asyncio.run(go())


def sql_error(url: str, statement: str) -> str | None:
    """Runs one statement; returns the SQLSTATE of the error it raised, or None when it worked."""
    try:
        execute(url, statement)
        return None
    except asyncpg.PostgresError as e:
        return e.sqlstate


def columns(url: str, table: str) -> dict[str, dict[str, Any]]:
    rows = fetch(
        url,
        "SELECT column_name, is_nullable, column_default, data_type FROM "
        "information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1",
        table,
    )
    return {r["column_name"]: dict(r) for r in rows}


def tables(url: str) -> set[str]:
    rows = fetch(
        url, "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
    )
    return {r["table_name"] for r in rows}


# Data written at revision 0001 (seats still have `label`), as the production database has it.
SAMPLE_0001 = """
INSERT INTO venues (id, name, city, capacity) VALUES
  (1, 'Blue Hall', 'Pune', 500),
  (2, 'Red Room', 'Goa', 80);
INSERT INTO events (id, venue_id, title, starts_at) VALUES
  (10, 1, 'Rock Night', '2027-03-01 19:30:00+05:30'),
  (11, 2, 'Jazz Brunch', '2027-03-02 11:00:00+00');
INSERT INTO seats (id, event_id, label, price_cents, booked_by) VALUES
  (100, 10, 'A1', 1500, NULL),
  (101, 10, 'A12', 1500, 'asha'),
  (102, 10, 'B3', 900, NULL),
  (103, 10, 'AA101', 0, 'ravi'),
  (104, 11, 'A1', 2500, NULL),
  (105, 11, 'C7', 2500, 'meera');
SELECT setval(pg_get_serial_sequence('venues', 'id'), 100);
SELECT setval(pg_get_serial_sequence('events', 'id'), 100);
SELECT setval(pg_get_serial_sequence('seats', 'id'), 1000);
"""
LABELS = {100: "A1", 101: "A12", 102: "B3", 103: "AA101", 104: "A1", 105: "C7"}
SPLIT = {
    100: ("A", 1),
    101: ("A", 12),
    102: ("B", 3),
    103: ("AA", 101),
    104: ("A", 1),
    105: ("C", 7),
}
BOOKED = {100: None, 101: "asha", 102: None, 103: "ravi", 104: None, 105: "meera"}
PRICES = {100: 1500, 101: 1500, 102: 900, 103: 0, 104: 2500, 105: 2500}
