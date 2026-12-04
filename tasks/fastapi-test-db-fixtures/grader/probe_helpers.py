"""Helpers for the grader's probe tests. You don't need to change or use this file."""

import asyncio
import os

import asyncpg
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, hash_password

TABLES = ("users", "events", "bookings")
PASSWORD_HASH = hash_password("probe-password-1")
EVENT = {
    "title": "Probe Night",
    "starts_at": "2030-05-01T20:00:00+00:00",
    "capacity": 10,
    "price_cents": 500,
}


async def counts(session: AsyncSession) -> dict[str, int]:
    """Row counts as the test's own session sees them."""
    return {t: await session.scalar(text(f"SELECT count(*) FROM {t}")) for t in TABLES}


async def committed_counts(db_url: str) -> dict[str, int]:
    """Row counts from a separate connection: only what was really committed."""
    dsn = make_url(db_url).set(drivername="postgresql").render_as_string(hide_password=False)
    conn = await asyncpg.connect(dsn, timeout=5)
    try:
        return {t: await conn.fetchval(f"SELECT count(*) FROM {t}") for t in TABLES}
    finally:
        await conn.close()


async def add_user(session: AsyncSession, email: str, role: str = "organiser") -> int:
    """A user flushed by the test's session (not committed). Returns its id."""
    row = await session.execute(
        text("INSERT INTO users (email, password_hash, role) VALUES (:e, :h, :r) RETURNING id"),
        {"e": email, "h": PASSWORD_HASH, "r": role},
    )
    return row.scalar_one()


def bearer(app, user_id: int, scopes: list[str]) -> dict[str, str]:
    token = create_access_token(app.state.settings, user_id, scopes)
    return {"Authorization": f"Bearer {token}"}


def record(**values: str) -> None:
    """Tells the grader something (the test database's name)."""
    out = os.environ.get("DEVTRAIL_PROBE_OUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            for k, v in values.items():
                f.write(f"{k}={v}\n")


async def within(request, seconds: float = 10):
    """Awaits a request, but fails instead of hanging when the app waits on the test's own locks."""
    try:
        return await asyncio.wait_for(request, seconds)
    except TimeoutError:
        raise AssertionError(
            f"The request waited over {seconds:g} s, most likely for a row that the test's own "
            "transaction has locked: the app's session is on another connection. Give each request "
            "a session on the test's connection."
        ) from None
