"""Sign-up, password login, refresh, logout and /users/me. You don't need to change this file.

The access token goes back in the JSON body (the page keeps it in memory). The refresh token goes
in the `refresh_token` cookie (app/core/cookies.py), which JavaScript can't read.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, Security
from fastapi.security import OAuth2PasswordRequestForm

from app.core.cookies import REFRESH_COOKIE, clear_refresh_cookie, set_refresh_cookie
from app.deps import Principal, SessionDep, SettingsDep, get_current_user
from app.schemas.auth import AccessTokenOut, MeOut, SignupIn, UserOut
from app.services import tokens, users

router = APIRouter(tags=["auth"])


@router.post("/auth/signup", response_model=UserOut, status_code=201)
async def signup(body: SignupIn, session: SessionDep):
    user = await users.signup(session, body)
    return UserOut(id=user.id, email=user.email, role=user.role)


@router.post("/auth/token", response_model=AccessTokenOut)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
):
    user = await users.authenticate(session, form.username, form.password)
    scopes = tokens.grant_scopes(user.role, form.scopes)
    access, refresh = await tokens.issue(session, settings, user, scopes)
    set_refresh_cookie(response, settings, refresh)
    return AccessTokenOut(
        access_token=access, expires_in=settings.access_token_minutes * 60, scope=" ".join(scopes)
    )


@router.post("/auth/refresh", response_model=AccessTokenOut)
async def refresh(request: Request, response: Response, session: SessionDep, settings: SettingsDep):
    access, new_refresh, scopes = await tokens.rotate(
        session, settings, request.cookies.get(REFRESH_COOKIE)
    )
    set_refresh_cookie(response, settings, new_refresh)
    return AccessTokenOut(
        access_token=access, expires_in=settings.access_token_minutes * 60, scope=" ".join(scopes)
    )


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, session: SessionDep) -> Response:
    await tokens.revoke(session, request.cookies.get(REFRESH_COOKIE))
    response = Response(status_code=204)
    clear_refresh_cookie(response)
    return response


@router.get("/users/me", response_model=MeOut)
async def me(principal: Annotated[Principal, Security(get_current_user)]):
    user = principal.user
    return MeOut(id=user.id, email=user.email, role=user.role, scopes=sorted(principal.scopes))
