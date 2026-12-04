"""Scopes at login, and access + rotating refresh tokens. TODO 3 (see the README, milestone 3)."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import User


def grant_scopes(role: str, requested: list[str]) -> list[str]:
    """As in fastapi-oauth-scopes: the requested scopes the role allows (all of them when nothing
    is requested), sorted; AppError("invalid_scope", ...) when nothing is left."""
    raise NotImplementedError("TODO 3")


async def issue(
    session: AsyncSession, settings: Settings, user: User, scopes: list[str]
) -> tuple[str, str]:
    """A login: a new refresh-token family that remembers `scopes`. Returns (access, refresh)."""
    raise NotImplementedError("TODO 3")


async def rotate(
    session: AsyncSession, settings: Settings, refresh: str | None
) -> tuple[str, str, list[str]]:
    """As in fastapi-refresh-tokens, plus scopes: returns (access, new refresh, scopes).

    `refresh` is None when the request had no cookie. The new tokens get the login's scopes, minus
    any the user's role no longer allows. Every failure: InvalidRefreshToken.
    """
    raise NotImplementedError("TODO 3")


async def revoke(session: AsyncSession, refresh: str | None) -> None:
    """Logout: revoke the whole family of this refresh token. None or unknown: nothing happens."""
    raise NotImplementedError("TODO 3")
