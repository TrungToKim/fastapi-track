from typing import Annotated

from fastapi import APIRouter, Cookie, Request, Response

from app.core.cookies import REFRESH_COOKIE, clear_refresh_cookie, set_refresh_cookie
from app.core.errors import TooManyRequestsError
from app.core.ratelimit import login_key, retry_after
from app.deps import CurrentUser, SessionDep, SettingsDep
from app.schemas.auth import LoginIn, MeOut, SignupIn, TokenOut, UserOut
from app.services import tokens, users

router = APIRouter(tags=["auth"])

RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]


def _token_out(settings: SettingsDep, access: str) -> TokenOut:
    return TokenOut(access_token=access, expires_in=settings.access_token_minutes * 60)


@router.post("/auth/signup", response_model=UserOut, status_code=201)
async def signup(body: SignupIn, session: SessionDep):
    return await users.signup(session, body)


@router.post("/auth/login", response_model=TokenOut)
async def login(
    body: LoginIn, request: Request, response: Response, session: SessionDep, settings: SettingsDep
):
    wait = request.app.state.login_limiter.hit(login_key(request, body.email))
    if wait is not None:  # counted before the password check: a limited login costs no Argon2
        raise TooManyRequestsError(
            "Too many login attempts. Try again later.", headers={"Retry-After": retry_after(wait)}
        )
    user = await users.login(session, body.email, body.password)
    access, refresh = await tokens.issue(session, settings, user.id)
    set_refresh_cookie(response, settings, refresh)
    return _token_out(settings, access)


@router.post("/auth/refresh", response_model=TokenOut)
async def refresh(
    response: Response, session: SessionDep, settings: SettingsDep, token: RefreshCookie = None
):
    access, new_refresh = await tokens.rotate(session, settings, token)
    set_refresh_cookie(response, settings, new_refresh)
    return _token_out(settings, access)


@router.post("/auth/logout", status_code=204)
async def logout(session: SessionDep, token: RefreshCookie = None) -> Response:
    await tokens.revoke(session, token)
    response = Response(status_code=204)
    clear_refresh_cookie(response)
    return response


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUser, session: SessionDep):
    return await users.me(session, user)
