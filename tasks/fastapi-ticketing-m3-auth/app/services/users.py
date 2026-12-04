"""Sign-up and password login."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.schemas.auth import MeOut, SignupIn


async def signup(session: AsyncSession, data: SignupIn) -> Any:
    """TODO: store the user with an Argon2id hash (email already trimmed and lowercased by SignupIn)
    and `email_verified` False. A taken email, also by two sign-ups at the same moment, is
    ConflictError (409): let the UNIQUE index decide. Argon2 takes tens of milliseconds of CPU:
    `await run_in_threadpool(hash_password, ...)` keeps other requests running."""
    raise NotImplementedError


async def login(session: AsyncSession, email: str, password: str) -> User:
    """TODO: the user whose (normalised) email and password match. Every failure (unknown email,
    wrong password, an account without a password) is the same AuthError (401), after exactly one
    Argon2 check."""
    raise NotImplementedError


async def me(session: AsyncSession, user: User) -> MeOut:
    """TODO: the user, with the providers linked to the account (["github"] or [])."""
    raise NotImplementedError
