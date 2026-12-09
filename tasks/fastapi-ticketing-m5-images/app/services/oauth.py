"""Sign in with GitHub: the authorization code flow with state and PKCE (S256).

GitHub's OAuth apps are OAuth 2.0, not OpenID Connect: there is no ID token to verify and no
nonce. After the code exchange, the callback asks GitHub's API who the user is (`GET /user` for
the numeric id, `GET /user/emails` for a verified primary address). The ID-token checks are in
FastAPI module 7, with an OpenID Connect provider.
"""

import base64
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError
from app.core.security import hash_token, new_token, same
from app.models import OAuthAccount, OAuthFlow, User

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
    """A path on this site, or "/". Never a URL a browser would take to another site."""
    if not value or len(value) > 2000:
        return "/"
    # "//evil.example" and "/\\evil.example" are other sites to a browser; a tab or a newline
    # inside the value is removed by the browser and can turn it into one. Plain paths only.
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return "/"
    return value


def pkce_challenge(verifier: str) -> str:
    """S256: BASE64URL(SHA256(verifier)) without padding (RFC 7636, section 4.2)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def start(
    session: AsyncSession, settings: Settings, return_to: str, link_user_id: uuid.UUID | None
) -> tuple[str, str]:
    """Stores a flow; returns (flow id for the cookie, authorization URL)."""
    flow_id, state, verifier = new_token(), new_token(), new_token()
    now = datetime.now(UTC)
    async with session.begin():
        await session.execute(delete(OAuthFlow).where(OAuthFlow.expires_at < now))  # old attempts
        session.add(
            OAuthFlow(
                id_hash=hash_token(flow_id),
                state=state,
                code_verifier=verifier,
                return_to="/settings" if link_user_id else safe_return_to(return_to),
                link_user_id=link_user_id,
                expires_at=now + timedelta(minutes=settings.oauth_flow_minutes),
            )
        )
    params = {
        "client_id": settings.oauth_client_id,
        "redirect_uri": settings.oauth_redirect_uri,  # the registered one, never from the request
        "scope": SCOPE,
        "state": state,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    return flow_id, f"{settings.oauth_authorization_endpoint}?{urlencode(params)}"


async def take_flow(session: AsyncSession, flow_id: str | None) -> OAuthFlow | None:
    """This browser's flow, deleted in the same statement: a flow works once."""
    if not flow_id:
        return None
    async with session.begin():
        flow = await session.scalar(
            delete(OAuthFlow).where(OAuthFlow.id_hash == hash_token(flow_id)).returning(OAuthFlow)
        )
    if flow is None or flow.expires_at <= datetime.now(UTC):
        return None
    return flow


async def _exchange_code(
    http: httpx.AsyncClient, settings: Settings, code: str, verifier: str
) -> str:
    """The code for GitHub's access token. GitHub answers most errors with a 200 and an `error`
    member, so the access token itself is what proves success."""
    assert settings.oauth_client_secret
    try:
        r = await http.post(
            settings.oauth_token_endpoint,
            data={
                "code": code,
                "redirect_uri": settings.oauth_redirect_uri,
                "code_verifier": verifier,
            },
            auth=(settings.oauth_client_id or "", settings.oauth_client_secret.get_secret_value()),
            headers={"Accept": "application/json"},  # else GitHub answers form-encoded
        )
        body = r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        raise OAuthFailed("failed") from None
    token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise OAuthFailed("failed")
    return token


async def _api(http: httpx.AsyncClient, settings: Settings, path: str, token: str) -> Any:
    try:
        r = await http.get(
            settings.oauth_api_url + path,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError):
        raise OAuthFailed("failed") from None


async def _github_user(
    http: httpx.AsyncClient, settings: Settings, token: str
) -> tuple[str, str | None]:
    """(GitHub's user id, the verified primary email or None). The id is a number that never
    changes; the login name and the profile's `email` can change, and the profile email isn't
    known to be verified, so only /user/emails decides the email."""
    user = await _api(http, settings, "/user", token)
    user_id = user.get("id") if isinstance(user, dict) else None
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        raise OAuthFailed("failed")
    emails = await _api(http, settings, "/user/emails", token)
    if not isinstance(emails, list):
        raise OAuthFailed("failed")
    for entry in emails:
        if (
            isinstance(entry, dict)
            and entry.get("primary") is True
            and entry.get("verified") is True
            and isinstance(entry.get("email"), str)
        ):
            return str(user_id), entry["email"].strip().lower()
    return str(user_id), None


async def _sign_in(session: AsyncSession, subject: str, email: str | None) -> User:
    try:
        async with session.begin():
            account = await session.scalar(
                select(OAuthAccount).where(
                    OAuthAccount.provider == PROVIDER, OAuthAccount.provider_user_id == subject
                )
            )
            if account is not None:  # a returning person, found by GitHub's id
                user = await session.get(User, account.user_id)
                assert user is not None
                return user
            if email is None:
                raise OAuthFailed("email-not-verified")
            taken = await session.scalar(select(User.id).where(func.lower(User.email) == email))
            if taken is not None:
                # Never link by email: the owner signs in with the password, then links GitHub
                # while signed in. Linking here would hand the account to whoever controls that
                # email at GitHub (or let a squatter's account absorb the victim's login).
                raise ConflictError(
                    "An account with this email exists: sign in, then link GitHub",
                    slug="email-taken",
                )
            user = User(email=email, password_hash=None, role="buyer", email_verified=True)
            session.add(user)
            await session.flush()
            session.add(OAuthAccount(user_id=user.id, provider=PROVIDER, provider_user_id=subject))
    except IntegrityError:  # the same new person twice at the same moment
        raise OAuthFailed("failed") from None
    return user


async def _link(session: AsyncSession, user_id: uuid.UUID, subject: str) -> None:
    try:
        async with session.begin():
            user = await session.get(User, user_id, with_for_update=True)
            if user is None:
                raise OAuthFailed("failed")
            accounts = (
                await session.scalars(
                    select(OAuthAccount).where(
                        OAuthAccount.provider == PROVIDER,
                        (OAuthAccount.provider_user_id == subject)
                        | (OAuthAccount.user_id == user_id),
                    )
                )
            ).all()
            if any(a.user_id == user_id and a.provider_user_id == subject for a in accounts):
                return  # linked already: nothing to do
            if accounts:  # this GitHub account has another user, or this user another account
                raise OAuthFailed("already-linked")
            session.add(OAuthAccount(user_id=user_id, provider=PROVIDER, provider_user_id=subject))
    except IntegrityError:
        raise OAuthFailed("already-linked") from None


async def finish(
    session: AsyncSession,
    settings: Settings,
    http: httpx.AsyncClient,
    flow: OAuthFlow,
    params: dict[str, str],
) -> User | None:
    """Checks the callback in order; returns the signed-in user, or None after a link."""
    if "error" in params:  # never reflect error_description: it is attacker-controlled text
        raise OAuthFailed("cancelled" if params["error"] == "access_denied" else "failed")
    state, code = params.get("state"), params.get("code")
    # Checked before the code is used: a callback made in someone else's browser stops here.
    if not state or not code or not same(state, flow.state):
        raise OAuthFailed("failed")
    token = await _exchange_code(http, settings, code, flow.code_verifier)
    subject, email = await _github_user(http, settings, token)
    # GitHub's token is not needed any more: never stored, logged or sent on.
    if flow.link_user_id is not None:
        await _link(session, flow.link_user_id, subject)
        return None
    return await _sign_in(session, subject, email)
