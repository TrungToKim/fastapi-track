"""Shared dependencies. TODO 4 is here: `get_current_user`."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

import httpx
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


def get_http(request: Request) -> httpx.AsyncClient:
    return request.app.state.http


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
HttpDep = Annotated[httpx.AsyncClient, Depends(get_http)]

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
    """TODO 4, as in fastapi-oauth-scopes: 401 for a missing or bad token or a deleted user, 403
    insufficient_scope (with the WWW-Authenticate challenge) when a needed scope is missing from
    the token or not allowed for the user's current role. Read the README's note on transactions."""
    raise NotImplementedError("TODO 4")
