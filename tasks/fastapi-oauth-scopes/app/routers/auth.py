"""Sign-up, login and /users/me. You don't need to change this file."""

from typing import Annotated

from fastapi import APIRouter, Depends, Security
from fastapi.security import OAuth2PasswordRequestForm

from app.core.security import create_access_token
from app.deps import Principal, SessionDep, SettingsDep, get_current_user
from app.schemas.api import MeOut, SignupIn, TokenOut, UserOut
from app.services import users
from app.services.auth import grant_scopes

router = APIRouter(tags=["auth"])


@router.post("/auth/signup", response_model=UserOut, status_code=201)
async def signup(body: SignupIn, session: SessionDep):
    user = await users.signup(session, body.email, body.password, body.role)
    return UserOut(id=user.id, email=user.email, role=user.role)


@router.post("/auth/token", response_model=TokenOut)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: SessionDep,
    settings: SettingsDep,
):
    user = await users.authenticate(session, form.username, form.password)
    # form.scopes: the form's `scope` field split on spaces ("events:read reports:read").
    scopes = grant_scopes(user.role, form.scopes)
    return TokenOut(
        access_token=create_access_token(settings, user.id, scopes),
        expires_in=settings.access_token_minutes * 60,
        scope=" ".join(scopes),
    )


@router.get("/users/me", response_model=MeOut)
async def me(principal: Annotated[Principal, Security(get_current_user)]):
    user = principal.user
    return MeOut(id=user.id, email=user.email, role=user.role, scopes=sorted(principal.scopes))
