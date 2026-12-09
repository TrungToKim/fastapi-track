"""Access tokens: HS256 JWTs, as in module 7. Milestone 3 adds passwords and refresh tokens here.

An access token says who is calling (`sub`, the user id) for 15 minutes. It carries no role: the
role is read from the database on every request, so a changed role takes effect at once.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.core.config import Settings

ALGORITHM = "HS256"


def create_access_token(
    settings: Settings,
    user_id: uuid.UUID | str,
    *,
    now: datetime | None = None,
    lifetime: timedelta | None = None,
) -> str:
    issued = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": issued,
        "exp": issued + (lifetime or timedelta(minutes=settings.access_token_minutes)),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    """The claims of a valid token. Raises jwt.InvalidTokenError for anything else."""
    return jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=[ALGORITHM],  # never the algorithm the token names
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
        options={"require": ["exp", "iat", "sub", "iss", "aud"]},
    )
