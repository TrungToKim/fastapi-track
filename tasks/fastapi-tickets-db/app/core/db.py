"""The async engine and the session factory.

TODO 1: `make_engine(url, echo=False)` returns an AsyncEngine for the URL (create_async_engine).
TODO 2: `make_sessionmaker(engine)` returns an async_sessionmaker of AsyncSession. Objects must stay
readable after a commit (no reload on first access: that reload would be lazy IO).
"""

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


def make_engine(url: str, echo: bool = False) -> AsyncEngine:
    raise NotImplementedError("TODO 1: create the async engine")


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    raise NotImplementedError("TODO 2: create the session factory")
