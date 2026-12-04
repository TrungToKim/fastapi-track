"""Sign-up and password login. TODO 2 (see the README, milestone 2)."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.schemas.auth import SignupIn


async def signup(session: AsyncSession, data: SignupIn) -> User:
    """A new user with an Argon2id password hash and `email_verified` False. A taken email (also by
    an account that only uses the OIDC login): ConflictError("email_taken", ...)."""
    raise NotImplementedError("TODO 2")


async def authenticate(session: AsyncSession, email: str, password: str) -> User:
    """The user, or AuthError("invalid_credentials", ...) for an unknown email, a wrong password and
    an account without a password, with exactly one password check in every case."""
    raise NotImplementedError("TODO 2")
