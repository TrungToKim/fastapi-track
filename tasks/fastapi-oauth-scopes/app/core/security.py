"""Passwords and access tokens (from the lessons). You don't need to change this file.

The access token carries the granted scopes in its `scope` claim, separated by spaces (the format of
RFC 9068, "JWT Profile for OAuth 2.0 Access Tokens"): `"events:read events:write"`.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import Settings

ALGORITHM = "HS256"
password_hash = PasswordHash.recommended()  # Argon2id
DUMMY_HASH = password_hash.hash(uuid.uuid4().hex)


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str | None) -> bool:
    if hashed is None:
        password_hash.verify(password, DUMMY_HASH)  # same timing for an unknown email
        return False
    return password_hash.verify(password, hashed)


def create_access_token(settings: Settings, user_id: int, scopes: Iterable[str]) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "scope": " ".join(sorted(scopes)),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    """The claims of a valid token. Raises jwt.InvalidTokenError (or a subclass) otherwise."""
    return jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=[ALGORITHM],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
        options={"require": ["exp", "iat", "sub", "iss", "aud"]},
    )
