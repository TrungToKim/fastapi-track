"""Refresh tokens: issue, rotate with reuse detection, revoke. Your code goes here.

Read the README first. The table is in app/models/refresh_token.py.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings


def new_refresh_token() -> str:
    """A new random refresh token: at least 32 random bytes, URL-safe text."""
    raise NotImplementedError("TODO 1")


def hash_refresh_token(token: str) -> str:
    """The value stored in refresh_tokens.token_hash: SHA-256 of the token, 64 hex characters."""
    raise NotImplementedError("TODO 1")


async def issue(session: AsyncSession, settings: Settings, user_id: int) -> str:
    """Starts a new family (one login) with one token. Returns the token itself."""
    raise NotImplementedError("TODO 2")


async def rotate(session: AsyncSession, settings: Settings, token: str) -> tuple[int, str]:
    """Exchanges a refresh token for a new one in the same family. Returns (user_id, new token).

    Raises InvalidRefreshToken for an unknown, expired or revoked token. A token that was already
    used is a reuse: revoke its whole family, then raise InvalidRefreshToken.
    """
    raise NotImplementedError("TODO 3")


async def revoke_family(session: AsyncSession, token: str) -> None:
    """Logout: revokes every token of this token's family. An unknown token changes nothing."""
    raise NotImplementedError("TODO 4")
