"""Fixtures for your own Ticketly test suite. You may change and extend this file.

- `db_url`: a database of its own for the run (`devtrail_test_<random>`), built by the Alembic
  migrations, dropped at the end. Never the database in DATABASE_URL.
- every test starts with empty tables (TRUNCATE), so tests can commit and race each other.
- `api` is the app with its lifespan; `browser(api)` is a client of it. Each request through the
  client runs in its own session on its own connection, so `asyncio.gather` gives real concurrency.
- `buyer()` / `organiser()` make a user with SQL and return the headers of an access token for it.

Run it: `uv run pytest tasks/<task-id>/tests` (PostgreSQL as for the task, port 5434).
"""

import asyncio
import secrets
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import jwt
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]  # the folder with app/, migrations/, alembic.ini
JWT_SECRET = "suite-secret-" + "s" * 40
SITE = "https://ticketly.test"


class _Env(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"


def dsn(url: str) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


async def _admin(sql: str) -> None:
    conn = await asyncpg.connect(dsn(_Env().database_url), timeout=5)
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    name = f"devtrail_test_{secrets.token_hex(4)}"
    asyncio.run(_admin(f'CREATE DATABASE "{name}"'))
    url = make_url(_Env().database_url).set(database=name).render_as_string(hide_password=False)
    try:
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.attributes["database_url"] = url
        cfg.attributes["configure_logger"] = False
        command.upgrade(cfg, "head")
        yield url
    finally:
        asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


async def sql(db_url: str, query: str, *args: Any) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(dsn(db_url))
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


@pytest.fixture(autouse=True)
async def clean(db_url: str) -> None:
    tables = await sql(
        db_url,
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
        "AND tablename <> 'alembic_version'",
    )
    names = ", ".join(f'"{t["tablename"]}"' for t in tables)
    await sql(db_url, f"TRUNCATE {names} RESTART IDENTITY CASCADE")


@pytest.fixture
async def api(db_url: str, tmp_path: Path) -> AsyncIterator[Any]:
    from app.core.config import Settings
    from app.main import create_app

    app = create_app(Settings(database_url=db_url, jwt_secret=JWT_SECRET, upload_dir=tmp_path))
    async with app.router.lifespan_context(app):
        yield app


def browser(app: Any) -> AsyncClient:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url=SITE)


@pytest.fixture
async def client(api: Any) -> AsyncIterator[AsyncClient]:
    async with browser(api) as c:
        yield c


def token(user_id: str) -> dict[str, str]:
    now = datetime.now(UTC)
    claims = {
        "sub": user_id,
        "iss": "https://ticketly.example",
        "aud": "ticketly-api",
        "iat": now,
        "exp": now + timedelta(minutes=15),
    }
    return {"Authorization": "Bearer " + jwt.encode(claims, JWT_SECRET, algorithm="HS256")}


async def user(db_url: str, role: str) -> dict[str, str]:
    [row] = await sql(
        db_url,
        "INSERT INTO users (email, role) VALUES ($1, $2) RETURNING id::text",
        f"{role}-{secrets.token_hex(4)}@example.com",
        role,
    )
    return token(row["id"])


async def buyer(db_url: str) -> dict[str, str]:
    return await user(db_url, "buyer")


async def organiser(db_url: str) -> dict[str, str]:
    return await user(db_url, "organiser")


async def event_on_sale(
    client: AsyncClient, db_url: str, seats_per_row: int = 4
) -> tuple[str, list[dict[str, Any]]]:
    """A published event with one row of seats. Returns (event id, seats)."""
    olu = await organiser(db_url)
    venue = (
        await client.post("/venues", json={"name": "Hall", "city": "Pune"}, headers=olu)
    ).json()
    starts = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    event = (
        await client.post(
            "/events",
            json={"venueId": venue["id"], "title": "Gig", "startsAt": starts},
            headers=olu,
        )
    ).json()
    section = {"name": "Stalls", "rows": ["A"], "seatsPerRow": seats_per_row, "priceCents": 1500}
    await client.post(f"/events/{event['id']}/seats", json={"sections": [section]}, headers=olu)
    await client.post(f"/events/{event['id']}/publish", headers=olu)
    seats = (await client.get(f"/events/{event['id']}/seats")).json()["items"]
    return event["id"], seats
