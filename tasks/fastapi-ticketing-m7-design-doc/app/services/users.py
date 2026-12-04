"""Sign-up and password login."""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.errors import AuthError, ConflictError
from app.core.security import hash_password, verify_password
from app.models import OAuthAccount, User
from app.schemas.auth import MeOut, SignupIn, normalise_email


async def signup(session: AsyncSession, data: SignupIn) -> User:
    user = User(
        email=data.email,
        # Argon2 takes tens of milliseconds of CPU: in a thread, so other requests keep running.
        password_hash=await run_in_threadpool(hash_password, data.password),
        role=data.role,
        email_verified=False,
    )
    try:
        async with session.begin():
            session.add(user)
    except IntegrityError:
        # The UNIQUE index decides, also for two sign-ups at the same moment: no SELECT first.
        raise ConflictError("An account with this email exists", slug="email-taken") from None
    return user


async def login(session: AsyncSession, email: str, password: str) -> User:
    """One 401 for every failure, after exactly one Argon2 check."""
    user = await session.scalar(
        select(User).where(func.lower(User.email) == normalise_email(email))
    )
    await session.commit()
    hashed = user.password_hash if user is not None else None
    if not await run_in_threadpool(verify_password, password, hashed) or user is None:
        raise AuthError("The email or the password is wrong", slug="invalid-credentials")
    return user


async def me(session: AsyncSession, user: User) -> MeOut:
    providers = (
        await session.scalars(select(OAuthAccount.provider).where(OAuthAccount.user_id == user.id))
    ).all()
    await session.commit()
    return MeOut(
        id=user.id,
        email=user.email,
        role=user.role,
        email_verified=user.email_verified,
        providers=sorted(providers),
    )
