"""The two cookies of the API. You don't need to change this file.

- `refresh_token`: the refresh token, for browsers. JavaScript can't read it (HttpOnly), it only
  travels over HTTPS (Secure), never on requests from other sites (SameSite=Strict), and only to
  /auth (Path), where refresh and logout live. The access token stays in the page's memory.
- `oidc_flow`: a random id for one "Log in with ..." attempt, for 10 minutes. SameSite=Lax, because
  the provider sends the browser back to /auth/oidc/callback with a top-level GET from its own site,
  and a Strict cookie would not come along.
"""

from fastapi import Response

from app.core.config import Settings

REFRESH_COOKIE = "refresh_token"
REFRESH_PATH = "/auth"
FLOW_COOKIE = "oidc_flow"
FLOW_PATH = "/auth/oidc"


def set_refresh_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=settings.refresh_token_days * 86400,
        path=REFRESH_PATH,
        secure=True,
        httponly=True,
        samesite="strict",
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        REFRESH_COOKIE, path=REFRESH_PATH, secure=True, httponly=True, samesite="strict"
    )


def set_flow_cookie(response: Response, settings: Settings, flow_id: str) -> None:
    response.set_cookie(
        FLOW_COOKIE,
        flow_id,
        max_age=settings.oidc_flow_minutes * 60,
        path=FLOW_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_flow_cookie(response: Response) -> None:
    response.delete_cookie(FLOW_COOKIE, path=FLOW_PATH, secure=True, httponly=True, samesite="lax")
