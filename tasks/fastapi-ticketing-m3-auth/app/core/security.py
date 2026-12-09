"""Passwords (Argon2id), access tokens (HS256 JWTs) and opaque random tokens.

An access token says who is calling (`sub`, the user id) for 15 minutes. It carries no role: the
role is read from the database on every request, so a changed role takes effect at once. Refresh
tokens and the OAuth values are random strings, never JWTs: only their SHA-256 is stored.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.core.config import Settings

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    """TODO: Argon2id with pwdlib's recommended cost (`PasswordHash.recommended()`)."""
    raise NotImplementedError


def verify_password(password: str, hashed: str | None) -> bool:
    """TODO: exactly one Argon2 check, whether or not there is a hash. With `None` (unknown email,
    provider-only account), check a dummy hash made with the same hasher and return False."""
    raise NotImplementedError


def new_token() -> str:
    """TODO: 32 random bytes, URL-safe (43 characters)."""
    raise NotImplementedError


def hash_token(token: str) -> str:
    """TODO: SHA-256 as 64 hex characters: what the database stores instead of the token."""
    raise NotImplementedError


def same(a: str, b: str) -> bool:
    """TODO: a constant-time comparison (secrets.compare_digest refuses non-ASCII str: compare
    bytes)."""
    raise NotImplementedError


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
