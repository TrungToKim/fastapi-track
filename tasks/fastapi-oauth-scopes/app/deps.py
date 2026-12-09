"""Shared dependencies. TODO 2 is here: `get_current_user`."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer, SecurityScopes
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.scopes import SCOPES
from app.models import User


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]

# `scopes` documents every scope in /docs (the Authorize dialog lets you tick them).
# auto_error=False: a missing header becomes our own 401 instead of FastAPI's default body.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token", scopes=SCOPES, auto_error=False)


@dataclass(frozen=True)
class Principal:
    """Who is calling, and what this request may do."""

    user: User
    scopes: frozenset[str]  # the token's scopes that the user's role still allows


async def get_current_user(
    security_scopes: SecurityScopes,
    token: Annotated[str | None, Depends(oauth2_scheme)],
    session: SessionDep,
    settings: SettingsDep,
) -> Principal:
    """TODO 2: see the README.

    - no token, or a token that `decode_access_token` refuses, or a user that no longer exists:
      AuthError (401)
    - the scopes this request needs are `security_scopes.scopes`; every one of them must be in the
      token's `scope` claim and allowed for the user's current role (ROLE_SCOPES): else
      ForbiddenError (403) with the WWW-Authenticate header from the README
    """
    raise NotImplementedError("TODO 2")
