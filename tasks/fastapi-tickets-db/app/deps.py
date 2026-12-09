"""Shared dependencies.

TODO 4: `get_session` gives each request its own AsyncSession from `request.app.state.sessionmaker`,
and closes it when the request ends, also when the endpoint raised.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    raise NotImplementedError("TODO 4: yield a session and close it afterwards")
    yield  # makes this function a generator, like the finished version


SessionDep = Annotated[AsyncSession, Depends(get_session)]
