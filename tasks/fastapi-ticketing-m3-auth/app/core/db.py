"""The async engine, the session factory and the readiness check."""

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: values loaded before commit() stay readable after it.
    return async_sessionmaker(engine, expire_on_commit=False)


async def database_ready(engine: AsyncEngine, timeout: float) -> bool:
    """True when the database answers `SELECT 1` within `timeout` seconds.

    A database that is down refuses the connection at once, but one that is overloaded or behind a
    broken network may never answer: asyncpg's own connect timeout is 60 seconds. The timeout here
    bounds the whole check, so /readyz answers in time either way.
    """
    try:
        async with asyncio.timeout(timeout):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        return True
    except Exception:  # any failure means "not ready"; the reason is never sent to the client
        return False
