"""Passwords, access tokens and scopes. You don't need to change this file."""

import secrets
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import Settings

ALGORITHM = "HS256"

SCOPES: dict[str, str] = {
    "events:write": "Create events",
    "bookings:read": "See your bookings",
    "bookings:write": "Book tickets",
}

# The most a role's token can hold. A token's scopes are checked against this on every request.
ROLE_SCOPES: dict[str, frozenset[str]] = {
    "organiser": frozenset({"events:write"}),
    "buyer": frozenset({"bookings:read", "bookings:write"}),
}

password_hash = PasswordHash.recommended()  # Argon2id
# Checked when the email is unknown, so every failed login costs one hash check.
DUMMY_HASH = password_hash.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str | None) -> bool:
    if hashed is None:
        password_hash.verify(password, DUMMY_HASH)
        return False
    return password_hash.verify(password, hashed)


def create_access_token(
    settings: Settings,
    user_id: int,
    scopes: Iterable[str],
    *,
    now: datetime | None = None,
    lifetime: timedelta | None = None,
) -> str:
    """A signed access token. `now` and `lifetime` exist for tests: a token issued two hours ago
    with the default 15-minute lifetime is an expired token."""
    issued = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "scope": " ".join(sorted(scopes)),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": issued,
        "exp": issued + (lifetime or timedelta(minutes=settings.access_token_minutes)),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=[ALGORITHM],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
        options={"require": ["exp", "iat", "sub", "iss", "aud"]},
    )
