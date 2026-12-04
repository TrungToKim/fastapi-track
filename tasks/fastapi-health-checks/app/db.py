"""The async engine. You don't need to change this file.

A small pool on purpose: two connections, and a request waits up to 30 s for a free one.
"""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_size=2, max_overflow=0, pool_timeout=30)
