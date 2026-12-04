"""Shared dependencies. You don't need to change this file.

`get_session` and `get_app_settings` are the two a test overrides most often:
`app.dependency_overrides[get_session] = ...`.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer, SecurityScopes
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthError, ForbiddenError
from app.core.security import ROLE_SCOPES, SCOPES, decode_access_token
from app.models import User


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request, from the factory the lifespan made."""
    async with request.app.state.sessionmaker() as session:
        yield session


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token", scopes=SCOPES, auto_error=False)


@dataclass(frozen=True)
class Principal:
    """Who is calling, and what this request may do."""

    user: User
    scopes: frozenset[str]  # the token's scopes that the user's role allows


async def get_current_user(
    security_scopes: SecurityScopes,
    token: Annotated[str | None, Depends(oauth2_scheme)],
    session: SessionDep,
    settings: SettingsDep,
) -> Principal:
    """401 when we don't know who is calling; 403 when they lack a scope the route needs."""
    challenge = "Bearer"
    if security_scopes.scopes:
        challenge = f'Bearer scope="{security_scopes.scope_str}"'
    if token is None:
        raise AuthError("not_authenticated", "Log in first", {"WWW-Authenticate": challenge})
    try:
        claims = decode_access_token(settings, token)
        user_id = int(claims["sub"])
        token_scopes = frozenset(str(claims.get("scope", "")).split())
    except (jwt.InvalidTokenError, ValueError):
        raise AuthError(
            "invalid_token",
            "The access token is invalid or expired",
            {"WWW-Authenticate": f'{challenge}, error="invalid_token"'},
        ) from None
    user = await session.get(User, user_id)
    await session.commit()  # ends the read transaction, so a route can open session.begin()
    if user is None:
        raise AuthError("invalid_token", "The access token is invalid or expired")
    allowed = token_scopes & ROLE_SCOPES.get(user.role, frozenset())
    missing = [s for s in security_scopes.scopes if s not in allowed]
    if missing:
        header = f'Bearer error="insufficient_scope", scope="{security_scopes.scope_str}"'
        raise ForbiddenError(
            "insufficient_scope",
            f"This needs the scope {' '.join(missing)}",
            {"WWW-Authenticate": header},
        )
    return Principal(user=user, scopes=allowed)
