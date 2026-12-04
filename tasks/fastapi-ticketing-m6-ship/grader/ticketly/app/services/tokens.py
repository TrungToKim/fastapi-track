"""Access tokens and rotating refresh tokens with reuse detection.

A login starts a family. Every refresh marks its token used and issues the next one in the same
family. A used token presented again means two parties hold it (one of them a thief): the whole
family is revoked, so both have to log in again.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthError
from app.core.security import create_access_token, hash_token, new_token
from app.models import RefreshToken


def _invalid() -> AuthError:
    return AuthError("The refresh token is invalid", slug="invalid-refresh-token")


def _new_row(
    settings: Settings, user_id: uuid.UUID, family_id: uuid.UUID
) -> tuple[RefreshToken, str]:
    token = new_token()
    row = RefreshToken(
        user_id=user_id,
        family_id=family_id,
        token_hash=hash_token(token),
        expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
    )
    return row, token


async def issue(session: AsyncSession, settings: Settings, user_id: uuid.UUID) -> tuple[str, str]:
    """A new family: (access token, refresh token)."""
    row, refresh = _new_row(settings, user_id, uuid.uuid4())
    async with session.begin():
        session.add(row)
    return create_access_token(settings, user_id), refresh


async def rotate(session: AsyncSession, settings: Settings, refresh: str | None) -> tuple[str, str]:
    if not refresh:
        raise _invalid()
    reused = False
    async with session.begin():
        row = await session.scalar(
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_token(refresh))
            .with_for_update()  # a second request with this token waits here, then sees used_at
        )
        now = datetime.now(UTC)
        if row is None or row.revoked_at is not None:
            raise _invalid()
        if row.used_at is not None:
            await session.execute(
                update(RefreshToken)
                .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            reused = True  # raise after the block, so the revocation is committed
        elif row.expires_at <= now:
            raise _invalid()
        else:
            row.used_at = now
            new_row, new_refresh = _new_row(settings, row.user_id, row.family_id)
            session.add(new_row)
    if reused:
        raise _invalid()
    return create_access_token(settings, row.user_id), new_refresh


async def revoke(session: AsyncSession, refresh: str | None) -> None:
    """Logout: the whole family of this token."""
    if not refresh:
        return
    async with session.begin():
        family = (
            select(RefreshToken.family_id)
            .where(RefreshToken.token_hash == hash_token(refresh))
            .scalar_subquery()
        )
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )


async def signed_in_user(session: AsyncSession, refresh: str | None) -> uuid.UUID | None:
    """The user of a live refresh token (the newest of its family), without rotating it.

    Used where a browser navigates (the GitHub link start and callback): it can't add an
    Authorization header, but it sends the refresh cookie (Path=/auth, SameSite=Lax)."""
    if not refresh:
        return None
    user_id = await session.scalar(
        select(RefreshToken.user_id).where(
            RefreshToken.token_hash == hash_token(refresh),
            RefreshToken.used_at.is_(None),
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > datetime.now(UTC),
        )
    )
    await session.commit()
    return user_id
