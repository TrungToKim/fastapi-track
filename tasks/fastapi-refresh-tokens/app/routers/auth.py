"""Auth routes. You don't need to change this file: your work is in services/refresh_tokens.py."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.security import OAuth2PasswordRequestForm

from app.core.security import create_access_token
from app.deps import CurrentUser, SessionDep, SettingsDep
from app.schemas.auth import RefreshIn, SignupIn, TokenPair, UserOut
from app.services import refresh_tokens, users

router = APIRouter(tags=["auth"])


@router.post("/auth/signup", response_model=UserOut, status_code=201)
async def signup(body: SignupIn, session: SessionDep):
    user = await users.signup(session, body.email, body.password)
    return UserOut(id=user.id, email=user.email)


@router.post("/auth/token", response_model=TokenPair)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: SessionDep,
    settings: SettingsDep,
):
    user = await users.authenticate(session, form.username, form.password)
    refresh = await refresh_tokens.issue(session, settings, user.id)
    return TokenPair(
        access_token=create_access_token(settings, user.id),
        refresh_token=refresh,
        expires_in=settings.access_token_minutes * 60,
    )


@router.post("/auth/refresh", response_model=TokenPair)
async def refresh(body: RefreshIn, session: SessionDep, settings: SettingsDep):
    user_id, new_refresh = await refresh_tokens.rotate(session, settings, body.refresh_token)
    return TokenPair(
        access_token=create_access_token(settings, user_id),
        refresh_token=new_refresh,
        expires_in=settings.access_token_minutes * 60,
    )


@router.post("/auth/logout", status_code=204)
async def logout(body: RefreshIn, session: SessionDep) -> Response:
    await refresh_tokens.revoke_family(session, body.refresh_token)
    return Response(status_code=204)


@router.get("/users/me", response_model=UserOut)
async def me(user: CurrentUser):
    return UserOut(id=user.id, email=user.email)
