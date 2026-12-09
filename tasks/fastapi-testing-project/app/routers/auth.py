"""Sign-up, password login and /users/me. You don't need to change this file."""

from typing import Annotated

from fastapi import APIRouter, Depends, Security
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.errors import AuthError, ConflictError
from app.core.security import ROLE_SCOPES, create_access_token, hash_password, verify_password
from app.deps import Principal, SessionDep, SettingsDep, get_current_user
from app.models import User
from app.schemas import AccessTokenOut, MeOut, SignupIn, UserOut

router = APIRouter(tags=["auth"])


@router.post("/auth/signup", response_model=UserOut, status_code=201)
async def signup(body: SignupIn, session: SessionDep):
    user = User(email=body.email, password_hash=hash_password(body.password), role=body.role)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ConflictError("email_taken", "An account with this email exists") from None
    return UserOut(id=user.id, email=user.email, role=user.role)


@router.post("/auth/token", response_model=AccessTokenOut)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: SessionDep,
    settings: SettingsDep,
):
    email = form.username.strip().lower()
    user = await session.scalar(select(User).where(User.email == email))
    if not verify_password(form.password, user.password_hash if user else None) or user is None:
        raise AuthError("invalid_credentials", "Wrong email or password")
    allowed = ROLE_SCOPES.get(user.role, frozenset())
    # A login asks for scopes (`scope=...` in the form); it gets those its role allows. Asking for
    # none means every scope of the role.
    scopes = sorted(allowed & set(form.scopes)) if form.scopes else sorted(allowed)
    token = create_access_token(settings, user.id, scopes)
    return AccessTokenOut(
        access_token=token, expires_in=settings.access_token_minutes * 60, scope=" ".join(scopes)
    )


@router.get("/users/me", response_model=MeOut)
async def me(principal: Annotated[Principal, Security(get_current_user)]):
    user = principal.user
    return MeOut(id=user.id, email=user.email, role=user.role, scopes=sorted(principal.scopes))
