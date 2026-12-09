"""Sign in with GitHub: the authorization code flow with state and PKCE (S256).

GitHub's OAuth apps are OAuth 2.0, not OpenID Connect: there is no ID token to verify and no
nonce. After the code exchange, the callback asks GitHub's API who the user is (`GET /user` for
the numeric id, `GET /user/emails` for a verified primary address). The ID-token checks are in
FastAPI module 7, with an OpenID Connect provider.
"""

import base64
import hashlib
import uuid
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import User

PROVIDER = "github"
SCOPE = "user:email"  # enough to read the verified addresses


class OAuthFailed(Exception):
    """The flow didn't work. `reason` goes into `?error=<reason>` on the page the user lands on."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def configured(settings: Settings) -> bool:
    return None not in (
        settings.oauth_client_id,
        settings.oauth_client_secret,
        settings.oauth_redirect_uri,
    )


def safe_return_to(value: str | None) -> str:
    """TODO: a plain path on this site, else "/". It starts with one "/" (not "//"), has no "\\",
    no whitespace or control characters, no scheme and no host. "/events/3?tab=seats" stays."""
    raise NotImplementedError


def pkce_challenge(verifier: str) -> str:
    """S256: BASE64URL(SHA256(verifier)) without padding (RFC 7636, section 4.2)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def start(
    session: AsyncSession, settings: Settings, return_to: str, link_user_id: uuid.UUID | None
) -> tuple[str, str]:
    """TODO: make the flow id, state and PKCE verifier (each `new_token()`), store the flow (the
    flow id's hash, never the id; the checked return_to, or "/settings" for a link;
    `link_user_id`; an expiry of `oauth_flow_minutes`), and return (flow id, authorization URL).
    The URL (`oauth_authorization_endpoint`) has client_id, redirect_uri (exactly the setting),
    scope SCOPE, state, code_challenge and code_challenge_method=S256."""
    raise NotImplementedError


async def take_flow(session: AsyncSession, flow_id: str | None) -> Any:
    """TODO: the flow of this browser's cookie, deleted in the same statement (a flow works once);
    None when there is no cookie, no such flow, or it has expired. The router reads its
    `link_user_id` and `return_to`."""
    raise NotImplementedError


async def finish(
    session: AsyncSession,
    settings: Settings,
    http: httpx.AsyncClient,
    flow: Any,
    params: dict[str, str],
) -> User | None:
    """TODO: check the callback, in this order, raising OAuthFailed(reason) for any failure:
    1. `error` from GitHub: "cancelled" for access_denied, else "failed" (never use
       error_description);
    2. `state` equals the flow's (constant time) BEFORE the code is used, and there is a `code`;
    3. exchange the code at `oauth_token_endpoint` (code, redirect_uri, code_verifier; client id
       and secret with HTTP Basic; `Accept: application/json`). GitHub answers most errors with a
       200 and an `error` member: only a string `access_token` is success. A network error, a
       non-200 or a body that isn't JSON: "failed", never a 500;
    4. ask GitHub who it is, with `Authorization: Bearer <access token>`: `GET
       {oauth_api_url}/user` gives the numeric `id` (store it as text), and `GET
       {oauth_api_url}/user/emails` the addresses: only the one with `primary` and `verified`
       both JSON true counts. Any error here: "failed";
    5. a link flow: link (github, id) to the flow's user and return None. A GitHub account linked
       to another user, or a second GitHub account for this user: "already-linked";
    6. a sign-in: the user linked to (github, id). New person: no verified primary email is
       "email-not-verified"; an existing account with that email is never linked here: raise
       ConflictError(..., slug="email-taken") (the router answers 409); else create the user
       (buyer, no password, email verified) and the link in one transaction. Return the user.
    GitHub's access token, the code and the verifier are never stored, logged or sent on."""
    raise NotImplementedError
