"""GET /auth/oauth/github/start and /callback. Both are browser navigations.

A failed flow (cancelled at GitHub, a bad state, GitHub unreachable) redirects to
`<page>?error=<reason>`, never a 500. Two outcomes of the shared contract are problem responses
instead: a GitHub email that belongs to an existing account (409 `email-taken`), and a link whose
user is no longer signed in (401 `sign-in-to-link`).
"""

from typing import Annotated

from fastapi import APIRouter, Cookie, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.core.cookies import (
    FLOW_COOKIE,
    REFRESH_COOKIE,
    clear_flow_cookie,
    set_flow_cookie,
    set_refresh_cookie,
)
from app.core.errors import AppError, AuthError, problem
from app.deps import SessionDep, SettingsDep
from app.services import oauth, tokens

router = APIRouter(prefix="/auth/oauth/github", tags=["auth"])

RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]


class NotConfigured(AppError):
    status = 503
    slug = "oauth-not-configured"
    title = "Sign in with GitHub is not configured"


def _sign_in_to_link() -> AuthError:
    return AuthError("Sign in before linking GitHub", slug="sign-in-to-link")


@router.get("/start")
async def start(
    session: SessionDep,
    settings: SettingsDep,
    refresh: RefreshCookie = None,
    return_to: Annotated[str | None, Query(alias="returnTo", max_length=2000)] = None,
    link: bool = False,
) -> RedirectResponse:
    if not oauth.configured(settings):
        raise NotConfigured("Set the OAUTH_* settings to turn it on")
    link_user_id = None
    if link:
        # Linking needs a signed-in user. A navigation can't carry the access token, but the
        # browser sends the refresh cookie (Path=/auth): it must be live, not used or revoked.
        link_user_id = await tokens.signed_in_user(session, refresh)
        if link_user_id is None:
            raise _sign_in_to_link()
    flow_id, url = await oauth.start(session, settings, return_to or "/", link_user_id)
    response = RedirectResponse(url, status_code=302)
    set_flow_cookie(response, settings, flow_id)
    return response


@router.get("/callback", response_model=None)
async def callback(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    refresh: RefreshCookie = None,
    flow_id: Annotated[str | None, Cookie(alias=FLOW_COOKIE)] = None,
) -> RedirectResponse | JSONResponse:
    flow = await oauth.take_flow(session, flow_id) if oauth.configured(settings) else None
    page = "/settings" if flow is not None and flow.link_user_id is not None else "/login"
    response: RedirectResponse | JSONResponse
    try:
        if flow is None:
            raise oauth.OAuthFailed("failed")
        if flow.link_user_id is not None:
            # Checked again here, not only at /start: the user may have logged out (or had the
            # token revoked) since. Before GitHub is asked anything.
            if await tokens.signed_in_user(session, refresh) != flow.link_user_id:
                raise _sign_in_to_link()
        user = await oauth.finish(
            session, settings, request.app.state.http, flow, dict(request.query_params)
        )
    except oauth.OAuthFailed as e:
        response = RedirectResponse(f"{page}?error={e.reason}", status_code=303)
        clear_flow_cookie(response)
        return response
    except AppError as e:
        response = problem(e.status, e.detail, slug=e.slug, title=e.title, headers=e.headers)
        clear_flow_cookie(response)
        return response
    if user is None:  # a link
        response = RedirectResponse("/settings?linked=github", status_code=303)
    else:
        _, refresh_token = await tokens.issue(session, settings, user.id)
        response = RedirectResponse(oauth.safe_return_to(flow.return_to), status_code=303)
        set_refresh_cookie(response, settings, refresh_token)
    clear_flow_cookie(response)
    return response
