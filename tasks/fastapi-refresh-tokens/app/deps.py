"""Shared dependencies. You don't need to change this file."""

from collections.abc import AsyncIterator
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthError
from app.core.security import decode_access_token
from app.models import User


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]

# auto_error=False: a missing header becomes our own 401 body instead of FastAPI's default.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token", auto_error=False)


async def get_current_user(
    token: Annotated[str | None, Depends(oauth2_scheme)],
    session: SessionDep,
    settings: SettingsDep,
) -> User:
    if token is None:
        raise AuthError("not_authenticated", "Log in first")
    try:
        claims = decode_access_token(settings, token)
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise AuthError("invalid_token", "The access token is invalid or expired") from None
    user = await session.get(User, user_id)
    if user is None:
        raise AuthError("invalid_token", "The access token is invalid or expired")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
