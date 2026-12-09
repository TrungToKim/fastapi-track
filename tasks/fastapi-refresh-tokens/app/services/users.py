"""Sign-up and password login. You don't need to change this file."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AuthError, ConflictError
from app.core.security import hash_password, verify_password
from app.models import User


async def signup(session: AsyncSession, email: str, password: str) -> User:
    user = User(email=email, password_hash=hash_password(password))
    try:
        async with session.begin():
            session.add(user)
    except IntegrityError:
        raise ConflictError("email_taken", "An account with this email exists") from None
    return user


async def authenticate(session: AsyncSession, email: str, password: str) -> User:
    user = await session.scalar(select(User).where(User.email == email.strip().lower()))
    # verify_password runs even for an unknown email, so both cases take the same time.
    if not verify_password(password, user.password_hash if user else None) or user is None:
        raise AuthError("invalid_credentials", "Incorrect email or password")
    await session.commit()  # end the transaction the SELECT started
    return user
