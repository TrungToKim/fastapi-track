"""The two cookies of the API.

- `refresh_token`: the refresh token, for browsers. JavaScript can't read it (HttpOnly), it only
  travels over HTTPS (Secure), and only to /auth (Path), where refresh, logout and the GitHub
  routes live. SameSite=Lax: other sites' POSTs (refresh, logout) never carry it, but GitHub's
  redirect back to the callback (a top-level GET) does, so a link callback can check that the
  user who started the link is still signed in. The access token stays in the page's memory.
- `__Host-oauth_flow`: a random id for one "Sign in with GitHub" attempt, for 10 minutes.
  SameSite=Lax for the same reason. The `__Host-` prefix makes browsers accept it only with
  Secure, Path=/ and no Domain, so a sibling subdomain can't plant its own flow in a victim's
  browser. The flow cookie binds the callback to the browser that started the flow; the refresh
  cookie, checked again at the callback, binds a link to a user who is still signed in.
"""

from fastapi import Response

from app.core.config import Settings

REFRESH_COOKIE = "refresh_token"
REFRESH_PATH = "/auth"
FLOW_COOKIE = "__Host-oauth_flow"
FLOW_PATH = "/"


def set_refresh_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=settings.refresh_token_days * 86400,
        path=REFRESH_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        REFRESH_COOKIE, path=REFRESH_PATH, secure=True, httponly=True, samesite="lax"
    )


def set_flow_cookie(response: Response, settings: Settings, flow_id: str) -> None:
    response.set_cookie(
        FLOW_COOKIE,
        flow_id,
        max_age=settings.oauth_flow_minutes * 60,
        path=FLOW_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_flow_cookie(response: Response) -> None:
    response.delete_cookie(FLOW_COOKIE, path=FLOW_PATH, secure=True, httponly=True, samesite="lax")
