"""The async engine and the session factory."""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def make_engine(url: str, echo: bool = False) -> AsyncEngine:
    # pool_pre_ping: test a pooled connection before handing it out (the server may have closed it).
    return create_async_engine(url, echo=echo, pool_pre_ping=True)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: after commit() the loaded values stay readable. With the default
    # (True) the next attribute access would reload the row, which is lazy IO and raises
    # MissingGreenlet in async code.
    return async_sessionmaker(engine, expire_on_commit=False)
