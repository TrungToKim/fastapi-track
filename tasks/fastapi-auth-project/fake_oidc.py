"""A strict OpenID Connect provider for the tests, in-process (no network). You don't need to change
this file, but reading it shows what a real provider checks.

- `approve(url)` plays the user's browser at the provider: it checks the authorization request the
  way a provider does and returns the callback URL (with `code` and `state`), or an error callback.
- `transport` is an httpx transport for the app's HTTP client: the token endpoint (checks the
  client's secret, the code, the redirect_uri and the PKCE verifier) and the JWKS endpoint.
- ID tokens are RS256 JWTs signed with a real RSA key, published as a JWKS. Tests can change the
  claims or the signature (`id_token_claims`, `sign_with`) to play an attacker.
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "https://id.example.test"
AUTHORIZE_URL = f"{ISSUER}/authorize"
TOKEN_URL = f"{ISSUER}/token"
JWKS_URL = f"{ISSUER}/jwks"


def _new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


# Made once per test run: RSA key generation is slow.
PROVIDER_KEY = _new_key()
NEXT_PROVIDER_KEY = _new_key()  # for key rotation
ATTACKER_KEY = _new_key()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def public_pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {**public, "kid": kid, "use": "sig", "alg": "RS256"}


@dataclass
class Grant:
    client_id: str
    redirect_uri: str
    code_challenge: str
    nonce: str | None
    identity: dict[str, Any]
    expires_at: float
    used: bool = False


@dataclass
class FakeOIDC:
    client_id: str
    client_secret: str
    redirect_uri: str
    # Who logs in at the provider next (set with login_as).
    identity: dict[str, Any] = field(default_factory=dict)
    # Every request to the token endpoint: {"form", "client_auth", "status", "error"}.
    token_requests: list[dict[str, Any]] = field(default_factory=list)
    jwks_requests: int = 0
    # Attack hooks for the next ID tokens:
    # id_token_claims(claims) -> claims; sign_with: "provider", "none", "hs256-public-pem",
    # "hs256-client-secret", "attacker-key", "unknown-kid".
    id_token_claims: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    sign_with: str = "provider"
    # Token endpoint answers: (status, body or text) to send instead of a token; or a network error.
    token_answer: tuple[int, Any] | None = None
    network_down: bool = False
    # The ID tokens and access tokens handed out (to prove they are stored and logged nowhere).
    issued: list[str] = field(default_factory=list)
    _codes: dict[str, Grant] = field(default_factory=dict)
    _key: rsa.RSAPrivateKey = PROVIDER_KEY
    _kid: str = "provider-key-1"

    # ------------------------------------------------------------------ the user at the provider

    def login_as(
        self, sub: str, email: str | None = None, email_verified: bool | None = True, **extra: Any
    ) -> None:
        identity: dict[str, Any] = {"sub": sub, **extra}
        if email is not None:
            identity["email"] = email
        if email_verified is not None:
            identity["email_verified"] = email_verified
        self.identity = identity

    def approve(self, authorization_url: str) -> str:
        """The user approves at the provider: returns the URL the provider redirects back to."""
        parts = urlsplit(authorization_url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == AUTHORIZE_URL, (
            f"the app must redirect to the authorization endpoint, got {authorization_url}"
        )
        q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        redirect_uri = q.get("redirect_uri", "")
        # A provider never redirects to an unregistered redirect_uri (it shows an error page).
        assert redirect_uri == self.redirect_uri, (
            f"redirect_uri must be the registered {self.redirect_uri!r}, got {redirect_uri!r}"
        )
        assert q.get("client_id") == self.client_id, f"unknown client_id {q.get('client_id')!r}"

        def error(code: str) -> str:
            params = {"error": code, "error_description": "<script>alert(1)</script>"}
            if "state" in q:
                params["state"] = q["state"]
            return f"{redirect_uri}?{urlencode(params)}"

        if q.get("response_type") != "code":
            return error("unsupported_response_type")
        if "openid" not in q.get("scope", "").split():
            return error("invalid_scope")
        # This provider, like OAuth 2.1, requires PKCE with S256.
        if q.get("code_challenge_method") != "S256" or len(q.get("code_challenge", "")) != 43:
            return error("invalid_request")
        code = secrets.token_urlsafe(24)
        self._codes[code] = Grant(
            client_id=q["client_id"],
            redirect_uri=redirect_uri,
            code_challenge=q["code_challenge"],
            nonce=q.get("nonce"),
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

    def rotate_keys(self) -> None:
        """The provider starts signing with a new key, published under a new kid."""
        self._key, self._kid = NEXT_PROVIDER_KEY, "provider-key-2"

    # ------------------------------------------------------------------ HTTP endpoints

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.network_down:
            raise httpx.ConnectError("connection refused", request=request)
        url = str(request.url.copy_with(query=None))
        if request.method == "GET" and url == JWKS_URL:
            self.jwks_requests += 1
            keys = [jwk(self._key, self._kid)]
            return httpx.Response(200, json={"keys": keys})
        if request.method == "POST" and url == TOKEN_URL:
            return self._token(request)
        return httpx.Response(404, json={"error": "not_found"})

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

        def fail(status: int, error: str) -> httpx.Response:
            record.update(status=status, error=error)
            return httpx.Response(status, json={"error": error})

        if self.token_answer is not None:
            status, body = self.token_answer
            record.update(status=status, error="forced")
            if isinstance(body, str):
                return httpx.Response(status, text=body)
            return httpx.Response(status, json=body)
        if not client_ok:
            return fail(401, "invalid_client")
        if form.get("grant_type") != "authorization_code":
            return fail(400, "unsupported_grant_type")
        grant = self._codes.get(form.get("code", ""))
        if grant is None or grant.used or grant.expires_at < time.time():
            return fail(400, "invalid_grant")
        grant.used = True  # a code works once
        if grant.client_id != self.client_id or form.get("redirect_uri") != grant.redirect_uri:
            return fail(400, "invalid_grant")
        verifier = form.get("code_verifier", "")
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        if not 43 <= len(verifier) <= 128 or challenge != grant.code_challenge:
            return fail(400, "invalid_grant")
        access_token = "provider-at-" + secrets.token_urlsafe(24)
        id_token = self._id_token(grant)
        self.issued += [access_token, id_token]
        record.update(status=200, error=None)
        return httpx.Response(
            200,
            json={
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "openid email",
                "id_token": id_token,
            },
        )

    def _id_token(self, grant: Grant) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": self.client_id,
            "iat": now,
            "exp": now + 300,
            "auth_time": now,
            **grant.identity,
        }
        if grant.nonce is not None:
            claims["nonce"] = grant.nonce
        if self.id_token_claims is not None:
            claims = self.id_token_claims(claims)
        return self.sign(claims)

    def sign(self, claims: dict[str, Any]) -> str:
        mode = self.sign_with
        if mode == "provider":
            return jwt.encode(claims, self._key, algorithm="RS256", headers={"kid": self._kid})
        if mode == "attacker-key":  # the provider's kid, someone else's key
            return jwt.encode(claims, ATTACKER_KEY, algorithm="RS256", headers={"kid": self._kid})
        if mode == "unknown-kid":
            return jwt.encode(claims, ATTACKER_KEY, algorithm="RS256", headers={"kid": "evil-1"})
        if mode == "none":
            return _unsigned(claims, {"alg": "none", "typ": "JWT", "kid": self._kid})
        if (
            mode == "hs256-public-pem"
        ):  # the classic RS/HS confusion: HMAC keyed with the public key
            return _hmac_token(claims, public_pem(self._key), self._kid)
        if mode == "hs256-client-secret":
            return _hmac_token(claims, self.client_secret.encode(), self._kid)
        raise ValueError(mode)


def _unsigned(claims: dict[str, Any], header: dict[str, Any]) -> str:
    return f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}."


def _hmac_token(claims: dict[str, Any], key: bytes, kid: str) -> str:
    header = {"alg": "HS256", "typ": "JWT", "kid": kid}
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    signature = hmac.new(key, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(signature)}"
