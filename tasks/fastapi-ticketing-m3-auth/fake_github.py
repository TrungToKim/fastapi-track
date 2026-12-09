"""A strict fake of GitHub's OAuth app endpoints and the two API calls Ticketly makes, in-process
(no network). You don't need to change this file, but reading it shows what GitHub checks.

- `approve(url)` plays the user's browser at GitHub: it checks the authorization request the way
  GitHub does and returns the callback URL (with `code` and `state`), or an error callback.
- `transport` is an httpx transport for the app's HTTP client:
  - the token endpoint checks the client's secret, the code, the redirect_uri and the PKCE
    verifier. Like GitHub, it answers most errors with 200 and an `error` member: check for an
    `access_token`, not just the status;
  - `GET /user` and `GET /user/emails` need `Authorization: Bearer <access token>`. The user's id
    is a number, and only `/user/emails` says which addresses are verified.

There is no ID token and no nonce: GitHub's OAuth apps are OAuth 2.0, not OpenID Connect.
"""

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import httpx

SITE = "https://github.example.test"
API = "https://api.github.example.test"
AUTHORIZE_URL = f"{SITE}/login/oauth/authorize"
TOKEN_URL = f"{SITE}/login/oauth/access_token"
SCOPE = "user:email"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@dataclass
class Grant:
    client_id: str
    redirect_uri: str
    code_challenge: str
    identity: dict[str, Any]
    expires_at: float
    used: bool = False


@dataclass
class FakeGitHub:
    client_id: str
    client_secret: str
    redirect_uri: str
    # Who signs in at GitHub next (set with login_as).
    identity: dict[str, Any] = field(default_factory=dict)
    # Every request to the token endpoint: {"form", "client_auth", "status", "error"}.
    token_requests: list[dict[str, Any]] = field(default_factory=list)
    # Every API request: (path, the access token it carried).
    api_requests: list[tuple[str, str | None]] = field(default_factory=list)
    # Answers to send instead of the real ones: (status, JSON body or text); or a network error.
    token_answer: tuple[int, Any] | None = None
    user_answer: tuple[int, Any] | None = None
    emails_answer: tuple[int, Any] | None = None
    network_down: bool = False
    # The access tokens handed out (to prove they are stored and logged nowhere).
    issued: list[str] = field(default_factory=list)
    _codes: dict[str, Grant] = field(default_factory=dict)
    _tokens: dict[str, dict[str, Any]] = field(default_factory=dict)

    # ------------------------------------------------------------------ the user at GitHub

    def login_as(
        self,
        user_id: int,
        email: str | None = None,
        verified: bool = True,
        login: str = "octo",
        other_emails: list[dict[str, Any]] | None = None,
    ) -> None:
        """The next person to approve. `email` is their primary address (verified or not);
        `other_emails` adds more entries to /user/emails."""
        emails = list(other_emails or [])
        if email is not None:
            emails.insert(0, {"email": email, "primary": True, "verified": verified})
        self.identity = {"id": user_id, "login": login, "emails": emails}

    def approve(self, authorization_url: str) -> str:
        """The user approves at GitHub: returns the URL GitHub redirects back to."""
        parts = urlsplit(authorization_url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == AUTHORIZE_URL, (
            f"the app must redirect to the authorization endpoint, got {authorization_url}"
        )
        q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        redirect_uri = q.get("redirect_uri", "")
        # GitHub never redirects to an unregistered redirect_uri (it shows an error page).
        assert redirect_uri == self.redirect_uri, (
            f"redirect_uri must be the registered {self.redirect_uri!r}, got {redirect_uri!r}"
        )
        assert q.get("client_id") == self.client_id, f"unknown client_id {q.get('client_id')!r}"

        def error(code: str) -> str:
            params = {"error": code, "error_description": "<script>alert(1)</script>"}
            if "state" in q:
                params["state"] = q["state"]
            return f"{redirect_uri}?{urlencode(params)}"

        # Without user:email, /user/emails would answer 404: refuse early, like a strict provider.
        if SCOPE not in q.get("scope", "").replace(",", " ").split():
            return error("invalid_scope")
        # This fake, like OAuth 2.1, requires PKCE with S256 (GitHub supports it).
        if q.get("code_challenge_method") != "S256" or len(q.get("code_challenge", "")) != 43:
            return error("invalid_request")
        code = secrets.token_urlsafe(24)
        self._codes[code] = Grant(
            client_id=q["client_id"],
            redirect_uri=redirect_uri,
            code_challenge=q["code_challenge"],
            identity=dict(self.identity),
            expires_at=time.time() + 600,
        )
        params = {"code": code}
        if "state" in q:
            params["state"] = q["state"]
        return f"{redirect_uri}?{urlencode(params)}"

    def deny(self, authorization_url: str, error: str = "access_denied") -> str:
        q = {k: v[0] for k, v in parse_qs(urlsplit(authorization_url).query).items()}
        params = {"error": error, "error_description": "The user said no <b>thanks</b>"}
        if "state" in q:
            params["state"] = q["state"]
        return f"{self.redirect_uri}?{urlencode(params)}"

    # ------------------------------------------------------------------ HTTP endpoints

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.network_down:
            raise httpx.ConnectError("connection refused", request=request)
        url = str(request.url.copy_with(query=None))
        if request.method == "POST" and url == TOKEN_URL:
            return self._token(request)
        if request.method == "GET" and url in (f"{API}/user", f"{API}/user/emails"):
            return self._api(request, url.removeprefix(API))
        return httpx.Response(404, json={"message": "Not Found"})

    def _client_auth(self, request: httpx.Request, form: dict[str, str]) -> tuple[str, bool]:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                raw = base64.b64decode(header[6:], validate=True).decode()
                cid, _, secret = raw.partition(":")
                ok = unquote(cid) == self.client_id and secrets.compare_digest(
                    unquote(secret).encode(), self.client_secret.encode()
                )
            except (ValueError, UnicodeDecodeError):
                ok = False
            return "client_secret_basic", ok
        if "client_secret" in form:
            ok = form.get("client_id") == self.client_id and secrets.compare_digest(
                form["client_secret"].encode(), self.client_secret.encode()
            )
            return "client_secret_post", ok
        return "none", False

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        method, client_ok = self._client_auth(request, form)
        record: dict[str, Any] = {"form": form, "client_auth": method}
        self.token_requests.append(record)

        def fail(error: str) -> httpx.Response:
            # GitHub's habit: an error in a 200 response.
            record.update(status=200, error=error)
            return httpx.Response(200, json={"error": error, "error_description": "nope"})

        if self.token_answer is not None:
            status, body = self.token_answer
            record.update(status=status, error="forced")
            if isinstance(body, str):
                return httpx.Response(status, text=body)
            return httpx.Response(status, json=body)
        if "json" not in request.headers.get("accept", ""):
            # GitHub answers a form-encoded body unless asked for JSON.
            record.update(status=200, error="not-json")
            return httpx.Response(200, text="error=accept_json_please")
        if not client_ok:
            return fail("incorrect_client_credentials")
        grant = self._codes.get(form.get("code", ""))
        if grant is None or grant.used or grant.expires_at < time.time():
            return fail("bad_verification_code")
        grant.used = True  # a code works once
        if grant.client_id != self.client_id or form.get("redirect_uri") != grant.redirect_uri:
            return fail("redirect_uri_mismatch")
        verifier = form.get("code_verifier", "")
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        if not 43 <= len(verifier) <= 128 or challenge != grant.code_challenge:
            return fail("bad_verification_code")
        access_token = "gho_" + secrets.token_urlsafe(27)
        self._tokens[access_token] = grant.identity
        self.issued.append(access_token)
        record.update(status=200, error=None)
        return httpx.Response(
            200, json={"access_token": access_token, "token_type": "bearer", "scope": SCOPE}
        )

    def _api(self, request: httpx.Request, path: str) -> httpx.Response:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else None
        self.api_requests.append((path, token))
        forced = self.user_answer if path == "/user" else self.emails_answer
        if forced is not None:
            status, body = forced
            if isinstance(body, str):
                return httpx.Response(status, text=body)
            return httpx.Response(status, json=body)
        identity = self._tokens.get(token or "")
        if identity is None:
            return httpx.Response(401, json={"message": "Bad credentials"})
        if path == "/user":
            primary = next((e for e in identity["emails"] if e.get("primary")), None)
            return httpx.Response(
                200,
                json={
                    "id": identity["id"],
                    "login": identity["login"],
                    # The public profile email: may be missing, and says nothing about verification.
                    "email": primary["email"] if primary else None,
                },
            )
        emails = [{"visibility": None, **e} for e in identity["emails"]]
        return httpx.Response(200, json=emails)
