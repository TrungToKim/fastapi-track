"""The "Log in with ..." routes. You don't need to change this file; see services/oidc.py.

- GET /auth/oidc/start?return_to=/path: sets the flow cookie and sends the browser to the provider.
- GET /auth/oidc/callback: the provider sends the browser back here. Success: the refresh cookie
  and a redirect to return_to; the page then calls POST /auth/refresh for an access token. Any
  failure: a redirect to /login?error=<reason>.
"""

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.core.cookies import FLOW_COOKIE, clear_flow_cookie, set_flow_cookie, set_refresh_cookie
from app.core.scopes import ROLE_SCOPES
from app.deps import HttpDep, SessionDep, SettingsDep
from app.services import oidc, tokens

router = APIRouter(tags=["oidc"])


@router.get("/auth/oidc/start")
async def start(session: SessionDep, settings: SettingsDep, return_to: str = "/"):
    flow_id, authorization_url = await oidc.start_login(session, settings, return_to)
    response = RedirectResponse(authorization_url, status_code=302)
    set_flow_cookie(response, settings, flow_id)
    return response


@router.get("/auth/oidc/callback")
async def callback(request: Request, session: SessionDep, settings: SettingsDep, http: HttpDep):
    try:
        user, return_to = await oidc.finish_login(
            session, settings, http, request.cookies.get(FLOW_COOKIE), dict(request.query_params)
        )
    except oidc.LoginFailed as e:
        response = RedirectResponse(f"/login?error={e.reason}", status_code=303)
        clear_flow_cookie(response)
        return response
    _, refresh = await tokens.issue(session, settings, user, sorted(ROLE_SCOPES[user.role]))
    response = RedirectResponse(return_to, status_code=303)
    clear_flow_cookie(response)
    set_refresh_cookie(response, settings, refresh)
    return response
