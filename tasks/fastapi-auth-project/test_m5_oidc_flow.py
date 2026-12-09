"""Milestone 5: the authorization code flow with PKCE, state and nonce."""

import base64
import hashlib

import pytest
from conftest import (
    CLIENT_ID,
    REDIRECT_URI,
    assert_failed,
    assert_same_site,
    bearer,
    browser,
    fetch,
    oidc_login,
    query,
    refresh,
    refresh_cookie,
    site_path,
    start,
)
from fake_oidc import AUTHORIZE_URL


async def test_start_redirects_to_the_provider_with_every_parameter(client) -> None:
    location = await start(client, "/events")
    assert location.startswith(AUTHORIZE_URL + "?"), location
    q = query(location)
    assert q["response_type"] == "code"
    assert q["client_id"] == CLIENT_ID
    assert q["redirect_uri"] == REDIRECT_URI, "use the registered redirect_uri, exactly"
    assert "openid" in q["scope"].split() and "email" in q["scope"].split(), q["scope"]
    assert q.get("code_challenge_method") == "S256", "PKCE with S256"
    assert len(q.get("code_challenge", "")) == 43, "an S256 challenge is 43 base64url characters"
    for name in ("state", "nonce"):
        assert len(q.get(name, "")) >= 43, f"{name} must be 32+ random bytes (43+ characters)"


async def test_start_sets_the_flow_cookie(client) -> None:
    r = await client.get("/auth/oidc/start", params={"return_to": "/"})
    cookie = r.headers.get("set-cookie", "")
    assert cookie.startswith("oidc_flow="), cookie
    lower = cookie.lower()
    assert "httponly" in lower and "secure" in lower and "samesite=lax" in lower, cookie
    assert "path=/auth/oidc" in lower and "max-age=600" in lower, cookie


async def test_every_start_is_new(client) -> None:
    a, b = query(await start(client)), query(await start(client))
    for name in ("state", "nonce", "code_challenge"):
        assert a[name] != b[name], f"{name} must be new for every login"


async def test_start_ignores_the_host_header(client) -> None:
    r = await client.get(
        "/auth/oidc/start",
        headers={"Host": "evil.example", "X-Forwarded-Host": "evil.example"},
    )
    assert query(r.headers["location"])["redirect_uri"] == REDIRECT_URI


async def test_a_new_person_gets_an_account_and_a_refresh_cookie(client, provider, db_url) -> None:
    r = await oidc_login(client, provider, return_to="/my/tickets")
    assert r.status_code == 303, f"{r.status_code} {r.text}"
    assert r.headers["location"] == "/my/tickets"
    assert refresh_cookie(client), "a successful login sets the refresh_token cookie"
    [req] = provider.token_requests
    assert req["status"] == 200, f"the token request failed at the provider: {req}"
    assert len(req["form"]["code_verifier"]) >= 43
    me_token = (await refresh(client)).json()["access_token"]
    me = await client.get("/users/me", headers=bearer(me_token))
    assert me.json()["email"] == "kim@example.com" and me.json()["role"] == "buyer", me.text
    [user] = await fetch(db_url, "SELECT email, password_hash, email_verified FROM users")
    assert user["password_hash"] is None and user["email_verified"] is True
    [ident] = await fetch(db_url, "SELECT provider, subject FROM oauth_identities")
    assert (ident["provider"], ident["subject"]) == ("example", "prov-1001")


async def test_pkce_verifier_matches_the_challenge(client, provider) -> None:
    provider.login_as("prov-1001", "kim@example.com")
    location = await start(client)
    challenge = query(location)["code_challenge"]
    await client.get(site_path(provider.approve(location)))
    verifier = provider.token_requests[0]["form"]["code_verifier"]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert digest.decode() == challenge


async def test_a_returning_person_is_found_by_sub(client, provider, db_url) -> None:
    await oidc_login(client, provider, sub="prov-7", email="kim@example.com")
    r = await oidc_login(client, provider, sub="prov-7", email="kim.new@example.com")
    assert r.status_code == 303 and r.headers["location"] == "/", r.headers.get("location")
    [user] = await fetch(db_url, "SELECT email FROM users")
    assert user["email"] == "kim@example.com", "same sub, same account"


async def test_login_csrf_a_callback_from_another_browser_is_refused(api, provider) -> None:
    async with browser(api) as attacker, browser(api) as victim:
        provider.login_as("attacker-sub", "mallory@example.com")
        callback = provider.approve(await start(attacker))
        # The victim opens the attacker's callback URL: without a flow of their own...
        r = await victim.get(site_path(callback))
        assert_failed(r)
        # ...and with a flow of their own (another state).
        await start(victim)
        r = await victim.get(site_path(callback))
        assert_failed(r)
        assert provider.token_requests == [], "the state is checked before the code is used"
        assert refresh_cookie(victim) is None


@pytest.mark.parametrize(
    "change",
    [
        {"state": None},
        {"state": ""},
        {"state": "x" * 43},
        {"state": "ü" * 43},
        {"code": None},
    ],
    ids=["no state", "empty state", "wrong state", "non-ASCII state", "no code"],
)
async def test_a_bad_callback_is_refused(client, provider, change) -> None:
    provider.login_as("prov-1", "kim@example.com")
    callback = query(provider.approve(await start(client)))
    for key, value in change.items():
        if value is None:
            callback.pop(key, None)
        else:
            callback[key] = value
    r = await client.get("/auth/oidc/callback", params=callback)
    assert_failed(r)
    assert provider.token_requests == []


async def test_a_replayed_callback_signs_nobody_in(client, provider) -> None:
    provider.login_as("prov-1", "kim@example.com")
    location = await start(client)
    callback = site_path(provider.approve(location))
    flow = client.cookies.get("oidc_flow")
    assert (await client.get(callback)).status_code == 303
    client.cookies.clear()
    client.cookies.set("oidc_flow", flow, domain="tickets.test", path="/auth/oidc")
    r = await client.get(callback)  # same URL, same cookie
    assert_failed(r)
    assert len(provider.token_requests) == 1, "a used flow must not reach the token endpoint again"


async def test_the_user_says_no(client, provider) -> None:
    provider.login_as("prov-1", "kim@example.com")
    r = await client.get(site_path(provider.deny(await start(client))))
    assert_failed(r, "cancelled")
    assert "script" not in r.headers["location"] and "thanks" not in r.headers["location"]
    r = await client.get(site_path(provider.deny(await start(client), "server_error")))
    assert_failed(r, "failed")
    assert provider.token_requests == []


@pytest.mark.parametrize(
    "answer",
    [
        (400, {"error": "invalid_grant"}),
        (500, "<html>Internal Server Error</html>"),
        (200, "not json"),
        (200, {"access_token": "at", "token_type": "Bearer"}),
        (200, {"access_token": "at", "id_token": 42}),
        (200, ["a", "list"]),
    ],
    ids=["invalid_grant", "500", "not json", "no id_token", "id_token not a string", "a list"],
)
async def test_token_endpoint_trouble_is_a_failed_login(client, provider, answer) -> None:
    provider.token_answer = answer
    assert_failed(await oidc_login(client, provider))


async def test_the_provider_being_down_is_a_failed_login(client, provider) -> None:
    provider.login_as("prov-1", "kim@example.com")
    callback = site_path(provider.approve(await start(client)))
    provider.network_down = True
    assert_failed(await client.get(callback))


async def test_an_expired_flow_is_refused(client, provider, db_url) -> None:
    provider.login_as("prov-1", "kim@example.com")
    callback = site_path(provider.approve(await start(client)))
    await fetch(db_url, "UPDATE oidc_flows SET expires_at = now() - interval '1 second'")
    assert_failed(await client.get(callback))
    assert provider.token_requests == []


EVIL_RETURNS = [
    "https://evil.example/",
    "//evil.example",
    "/\\evil.example",
    "\\\\evil.example",
    "/\t/evil.example",
    "/\n/evil.example",
    "/　/evil.example",
    "https:evil.example",
    "javascript:alert(1)",
    "evil.example",
    "@evil.example",
    "",
]


@pytest.mark.parametrize("return_to", EVIL_RETURNS, ids=repr)
async def test_return_to_never_leaves_the_site(client, provider, return_to: str) -> None:
    r = await oidc_login(client, provider, return_to=return_to)
    assert r.status_code == 303, r.text
    location = r.headers["location"]
    assert_same_site(location)
    assert location == "/", f"return_to={return_to!r} must fall back to '/', got {location!r}"


@pytest.mark.parametrize("return_to", ["/events/3?tab=seats", "/%2F%2Fevil.example", "/a//b"])
async def test_return_to_keeps_plain_paths(client, provider, return_to: str) -> None:
    r = await oidc_login(client, provider, return_to=return_to)
    assert r.headers["location"] == return_to
    assert_same_site(r.headers["location"])
