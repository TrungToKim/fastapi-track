"""Passwords (Argon2id), access tokens (HS256 JWTs) and opaque random tokens.

An access token says who is calling (`sub`, the user id) for 15 minutes. It carries no role: the
role is read from the database on every request, so a changed role takes effect at once. Refresh
tokens and the OAuth values are random strings, never JWTs: only their SHA-256 is stored.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import Settings

ALGORITHM = "HS256"

password_hash = PasswordHash.recommended()  # Argon2id with pwdlib's recommended cost
# Checked when there is no password to check (unknown email, provider-only account), with the same
# hasher and so the same cost: every failed login takes as long as a real one.
DUMMY_HASH = password_hash.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str | None) -> bool:
    """Exactly one Argon2 check, whether or not there is a hash."""
    if hashed is None:
        password_hash.verify(password, DUMMY_HASH)
        return False
    return password_hash.verify(password, hashed)


def new_token() -> str:
    """32 random bytes, URL-safe (43 characters)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """SHA-256 as 64 hex characters: what the database stores instead of the token."""
    return hashlib.sha256(token.encode()).hexdigest()


def same(a: str, b: str) -> bool:
    """Constant-time comparison (compare_digest refuses non-ASCII str, so compare bytes)."""
    return secrets.compare_digest(a.encode(), b.encode())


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
