"""Passwords, access tokens and random tokens. TODO 1 (see the README, milestone 1)."""

from collections.abc import Iterable
from typing import Any

from app.core.config import Settings


def hash_password(password: str) -> str:
    """An Argon2id hash (pwdlib's PasswordHash.recommended())."""
    raise NotImplementedError("TODO 1")


def verify_password(password: str, hashed: str | None) -> bool:
    """True when the password matches. With `hashed=None` (no password to check) it still runs one
    verification, against a dummy hash, and returns False."""
    raise NotImplementedError("TODO 1")


def create_access_token(settings: Settings, user_id: int, scopes: Iterable[str]) -> str:
    """An HS256 JWT: sub (the user id as a string), scope (space-separated), iss, aud, iat, exp."""
    raise NotImplementedError("TODO 1")


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    """The claims of a valid access token. Else raises jwt.InvalidTokenError (or a subclass)."""
    raise NotImplementedError("TODO 1")


def new_token() -> str:
    """A random opaque token (refresh tokens, the OIDC flow id, state, nonce, PKCE verifier)."""
    raise NotImplementedError("TODO 1")


def hash_token(token: str) -> str:
    """SHA-256 of a token as 64 hex characters: what the database stores instead of the token."""
    raise NotImplementedError("TODO 1")
