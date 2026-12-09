"""The async engine, the session factory and the readiness check."""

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
    """True when the database answers `SELECT 1` within `timeout` seconds, else False.

    TODO: run `SELECT 1` on a connection from the engine. Bound the whole check (connecting and
    querying) with `timeout`: a database that hangs must not hang /readyz (asyncpg's own connect
    timeout is 60 s). Any failure means "not ready"; never let the driver's error reach a client.
    """
    return False
