"""Shared dependencies: the session, the settings and who is calling.

- `CurrentUser`: a valid access token for an existing user, else 401.
- `OptionalUser`: the same, or None when there is no token (public routes that show more to owners).
- `Organiser`: a `CurrentUser` whose role is organiser, else 403.
- `Buyer`: a `CurrentUser` whose role is buyer, else 403.
"""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthError, ForbiddenError
from app.core.security import decode_access_token
from app.models import User


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request, from the factory the lifespan made."""
    async with request.app.state.sessionmaker() as session:
        yield session


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]

bearer = HTTPBearer(auto_error=False)
BearerDep = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


async def get_optional_user(
    credentials: BearerDep, session: SessionDep, settings: SettingsDep
) -> User | None:
    if credentials is None:
        return None
    try:
        claims = decode_access_token(settings, credentials.credentials)
        user_id = uuid.UUID(str(claims["sub"]))
    except (jwt.InvalidTokenError, ValueError):
        raise AuthError(
            "The access token is invalid or expired",
            slug="invalid-token",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from None
    user = await session.get(User, user_id)
    # End the read transaction, so a route can open `async with session.begin():`.
    await session.commit()
    if user is None:  # deleted since the token was issued
        raise AuthError("The access token is invalid or expired", slug="invalid-token")
    return user


OptionalUser = Annotated[User | None, Depends(get_optional_user)]


async def get_current_user(user: OptionalUser) -> User:
    if user is None:
        raise AuthError("Log in first")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_organiser(user: CurrentUser) -> User:
    if user.role != "organiser":
        raise ForbiddenError("Only organisers can do this", slug="organisers-only")
    return user


Organiser = Annotated[User, Depends(get_organiser)]


async def get_buyer(user: CurrentUser) -> User:
    if user.role != "buyer":
        raise ForbiddenError("Only buyers can do this", slug="buyers-only")
    return user


Buyer = Annotated[User, Depends(get_buyer)]
