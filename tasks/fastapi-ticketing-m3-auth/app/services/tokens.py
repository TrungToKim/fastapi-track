"""Access tokens and rotating refresh tokens with reuse detection.

A login starts a family. Every refresh marks its token used and issues the next one in the same
family. A used token presented again means two parties hold it (one of them a thief): the whole
family is revoked, so both have to log in again.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings


async def issue(session: AsyncSession, settings: Settings, user_id: uuid.UUID) -> tuple[str, str]:
    """TODO: a new family. Returns (access token, refresh token); only the refresh token's SHA-256
    is stored, with an expiry of `refresh_token_days`."""
    raise NotImplementedError


async def rotate(session: AsyncSession, settings: Settings, refresh: str | None) -> tuple[str, str]:
    """TODO: the next (access token, refresh token) of this token's family, or AuthError (401):
    missing, unknown, revoked or expired. A token that was used already revokes its whole family
    (commit the revocation before you raise). Two refreshes with one token at the same moment
    have one winner: lock the token's row."""
    raise NotImplementedError


async def revoke(session: AsyncSession, refresh: str | None) -> None:
    """TODO: logout: revoke the whole family of this token. No token: nothing to do."""
    raise NotImplementedError


async def signed_in_user(session: AsyncSession, refresh: str | None) -> uuid.UUID | None:
    """TODO: the user of a live refresh token (the newest of its family: not used, not revoked, not
    expired), without rotating it; else None. The GitHub link start uses it: a browser
    navigation can't carry the access token, but it sends the refresh cookie to /auth."""
    raise NotImplementedError
