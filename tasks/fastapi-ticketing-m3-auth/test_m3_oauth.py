"""Milestone 3: Sign in with GitHub. State and PKCE, the user from GitHub's API (a numeric id and a
verified primary email), accounts found by GitHub's id, and linking only while signed in."""

import base64
import hashlib
import logging

import httpx
import pytest
from conftest import (
    CLIENT_ID,
    CLIENT_SECRET,
    PROBLEM_BASE,
    REDIRECT_URI,
    assert_failed,
    assert_problem,
    assert_redirect,
    assert_same_site,
    bearer,
    browser,
    database_text,
    fetch,
    login,
    make_api,
    oauth_login,
    query,
    refresh_cookie,
    set_cookie_headers,
    signup,
    site_path,
    start,
)
from fake_github import AUTHORIZE_URL, SCOPE


async def _users(db_url: str) -> list[str]:
    return [r["email"] for r in await fetch(db_url, "SELECT email FROM users ORDER BY email")]


async def _accounts(db_url: str) -> list[tuple[str, str, str]]:
    rows = await fetch(
        db_url,
        "SELECT u.email, a.provider, a.provider_user_id FROM oauth_accounts a "
        "JOIN users u ON u.id = a.user_id ORDER BY a.provider_user_id",
    )
    return [(r["email"], r["provider"], r["provider_user_id"]) for r in rows]


def _flow_cleared(r: httpx.Response) -> bool:
    return any(
        c.startswith("__Host-oauth_flow=") and ("max-age=0" in c.lower() or '=""' in c)
        for c in set_cookie_headers(r)
    )


async def test_start_redirects_to_github_with_every_parameter(client) -> None:
    location = await start(client, "/events")
    assert location.startswith(AUTHORIZE_URL + "?"), location
    q = query(location)
    assert q["client_id"] == CLIENT_ID, q
    assert q["redirect_uri"] == REDIRECT_URI, "use the registered redirect_uri, exactly"
    assert SCOPE in q.get("scope", "").replace(",", " ").split(), (
        f"ask for {SCOPE}: without it GitHub won't list the verified emails"
    )
    assert q.get("code_challenge_method") == "S256", "PKCE with S256"
    assert len(q.get("code_challenge", "")) == 43, "an S256 challenge is 43 base64url characters"
    assert len(q.get("state", "")) >= 43, "state must be 32+ random bytes (43+ characters)"
    again = query(await start(client))
    for name in ("state", "code_challenge"):
        assert again[name] != q[name], f"{name} must be new for every sign-in"


async def test_start_sets_the_flow_cookie(client) -> None:
    r = await client.get("/auth/oauth/github/start")
    cookies = [c for c in set_cookie_headers(r) if c.startswith("__Host-oauth_flow=")]
    assert len(cookies) == 1, f"the flow cookie is __Host-oauth_flow: {set_cookie_headers(r)}"
    attributes = {part.strip().lower() for part in cookies[0].split(";")}
    for attribute in ["httponly", "secure", "samesite=lax", "path=/", "max-age=600"]:
        assert attribute in attributes, f"the flow cookie needs {attribute}: {cookies[0]}"
    assert not any(a.startswith("domain=") for a in attributes), "a __Host- cookie has no Domain"


async def test_without_settings_the_routes_say_so(db_url) -> None:
    async with httpx.AsyncClient() as http:
        app = make_api(db_url, http, oauth_client_id=None)
        async with app.router.lifespan_context(app), browser(app) as c:
            body = assert_problem(await c.get("/auth/oauth/github/start"), 503)
    assert body["type"] == PROBLEM_BASE + "oauth-not-configured", body


async def test_a_new_person_gets_an_account_and_a_refresh_cookie(client, provider, db_url) -> None:
    r = await oauth_login(client, provider, github_id=1001, return_to="/my/tickets")
    assert_redirect(r, "/my/tickets")
    assert refresh_cookie(client), "a successful sign-in sets the refresh_token cookie"
    [request] = provider.token_requests
    assert request["error"] is None, f"the token request failed at GitHub: {request}"
    token = (await client.post("/auth/refresh")).json()["accessToken"]
    me = await client.get("/me", headers=bearer(token))
    assert me.status_code == 200, me.text
    assert me.json()["email"] == "kim@example.com" and me.json()["role"] == "buyer", me.text
    assert me.json()["emailVerified"] is True, me.text
    [user] = await fetch(db_url, "SELECT password_hash, email_verified FROM users")
    assert user["password_hash"] is None and user["email_verified"] is True
    assert await _accounts(db_url) == [("kim@example.com", "github", "1001")], (
        "store GitHub's numeric user id (as text): logins and emails can change, the id can't"
    )


async def test_the_app_asks_githubs_api_with_the_access_token(client, provider) -> None:
    await oauth_login(client, provider)
    [token] = provider.issued
    paths = sorted(path for path, _ in provider.api_requests)
    assert paths == ["/user", "/user/emails"], f"ask GET /user and GET /user/emails: {paths}"
    assert all(sent == token for _, sent in provider.api_requests), (
        "send GitHub's access token as `Authorization: Bearer <token>`"
    )


async def test_the_pkce_verifier_matches_the_challenge(client, provider) -> None:
    provider.login_as(1, "kim@example.com")
    location = await start(client)
    await client.get(site_path(provider.approve(location)))
    verifier = provider.token_requests[0]["form"]["code_verifier"]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert digest.decode() == query(location)["code_challenge"]


async def test_a_returning_person_is_found_by_githubs_id(client, provider, db_url) -> None:
    await oauth_login(client, provider, github_id=7, email="kim@example.com")
    r = await oauth_login(
        client, provider, github_id=7, email="kim.new@example.com", verified=False
    )
    assert_redirect(r, "/")
    assert await _users(db_url) == ["kim@example.com"], "same GitHub id, same account"


async def test_an_existing_email_is_never_linked_by_a_sign_in(client, provider, db_url) -> None:
    await signup(client, "kim@example.com")
    await fetch(db_url, "UPDATE users SET email_verified = true")
    r = await oauth_login(client, provider, github_id=666, email="KIM@example.com")
    body = assert_problem(r, 409)
    assert body["type"] == PROBLEM_BASE + "email-taken", body
    assert refresh_cookie(client) is None and "refresh_token=" not in " ".join(
        set_cookie_headers(r)
    ), "a refused sign-in sets no refresh token"
    assert _flow_cleared(r), "the used flow's cookie is cleared"
    assert await _accounts(db_url) == [], (
        "never link by email: whoever controls that email at GitHub would get the account. "
        "The owner signs in with the password, then links GitHub."
    )


UNVERIFIED = {
    "primary not verified": {"email": "new@example.com", "verified": False},
    "no emails": {"email": None},
    "verified but not primary": {
        "email": None,
        "other_emails": [{"email": "new@example.com", "primary": False, "verified": True}],
    },
    "verified as a string": {
        "email": None,
        "other_emails": [{"email": "new@example.com", "primary": True, "verified": "true"}],
    },
}


@pytest.mark.parametrize("why", UNVERIFIED)
async def test_a_new_person_needs_a_verified_primary_email(client, provider, db_url, why) -> None:
    provider.login_as(2, **UNVERIFIED[why])
    r = await client.get(site_path(provider.approve(await start(client))))
    assert_failed(r, "email-not-verified")
    assert await _users(db_url) == []


async def test_the_profile_email_is_not_proof(client, provider, db_url) -> None:
    """GET /user shows the profile email, but only /user/emails says whether it is verified."""
    provider.login_as(3, "new@example.com", verified=False)
    provider.user_answer = (200, {"id": 3, "login": "x", "email": "new@example.com"})
    r = await client.get(site_path(provider.approve(await start(client))))
    assert_failed(r, "email-not-verified")
    assert await _users(db_url) == []


async def test_login_csrf_a_callback_from_another_browser_is_refused(api, provider) -> None:
    async with browser(api) as attacker, browser(api) as victim:
        provider.login_as(4, "mallory@example.com")
        callback = provider.approve(await start(attacker))
        assert_failed(await victim.get(site_path(callback)))  # no flow cookie
        await start(victim)
        assert_failed(await victim.get(site_path(callback)))  # a flow with another state
        assert provider.token_requests == [], "check the state before the code is used"
        assert refresh_cookie(victim) is None


@pytest.mark.parametrize(
    "change",
    [{"state": None}, {"state": "x" * 43}, {"state": "ü" * 43}, {"code": None}],
    ids=["no state", "wrong state", "non-ASCII state", "no code"],
)
async def test_a_bad_callback_is_refused(client, provider, change) -> None:
    provider.login_as(1, "kim@example.com")
    callback = query(provider.approve(await start(client)))
    for key, value in change.items():
        if value is None:
            callback.pop(key, None)
        else:
            callback[key] = value
    assert_failed(await client.get("/auth/oauth/github/callback", params=callback))
    assert provider.token_requests == []


async def test_a_replayed_callback_signs_nobody_in(client, provider) -> None:
    provider.login_as(1, "kim@example.com")
    callback = site_path(provider.approve(await start(client)))
    flow = client.cookies.get("__Host-oauth_flow")
    assert (await client.get(callback)).status_code == 303
    client.cookies.clear()
    client.cookies.set("__Host-oauth_flow", flow or "", domain="ticketly.test", path="/")
    assert_failed(await client.get(callback))
    assert len(provider.token_requests) == 1, "a used flow must not reach the token endpoint again"


async def test_the_user_says_no(client, provider) -> None:
    provider.login_as(1, "kim@example.com")
    r = await client.get(site_path(provider.deny(await start(client))))
    assert_failed(r, "cancelled")
    assert "script" not in r.headers["location"] and "thanks" not in r.headers["location"]
    assert_failed(await client.get(site_path(provider.deny(await start(client), "server_error"))))
    assert provider.token_requests == []


@pytest.mark.parametrize(
    "answer",
    [
        (200, {"error": "bad_verification_code", "error_description": "The code is wrong"}),
        (500, "<html>oops</html>"),
        (200, "not json"),
        (200, {"token_type": "bearer"}),
        (200, {"access_token": ""}),
    ],
    ids=["error in a 200", "500", "not json", "no access_token", "empty access_token"],
)
async def test_token_endpoint_trouble_is_a_failed_sign_in(client, provider, db_url, answer) -> None:
    provider.token_answer = answer
    assert_failed(await oauth_login(client, provider))
    assert await _users(db_url) == []


@pytest.mark.parametrize(
    ("which", "answer"),
    [
        ("user", (401, {"message": "Bad credentials"})),
        ("user", (200, {"login": "octo"})),
        ("user", (200, {"id": "1001", "login": "octo"})),
        ("user", (200, {"id": True, "login": "octo"})),
        ("user", (200, "not json")),
        ("emails", (500, {"message": "oops"})),
        ("emails", (200, {"email": "kim@example.com"})),
    ],
    ids=["401", "no id", "string id", "boolean id", "not json", "emails 500", "emails not a list"],
)
async def test_api_trouble_is_a_failed_sign_in(client, provider, db_url, which, answer) -> None:
    setattr(provider, f"{which}_answer", answer)
    assert_failed(await oauth_login(client, provider))
    assert await _users(db_url) == [] and await _accounts(db_url) == []


async def test_github_being_down_is_a_failed_sign_in(client, provider) -> None:
    provider.login_as(1, "kim@example.com")
    callback = site_path(provider.approve(await start(client)))
    provider.network_down = True
    assert_failed(await client.get(callback))


EVIL_RETURNS = [
    "https://evil.example/",
    "//evil.example",
    "/\\evil.example",
    "/\t/evil.example",
    "https:evil.example",
    "javascript:alert(1)",
    "",
]


@pytest.mark.parametrize("return_to", EVIL_RETURNS, ids=repr)
async def test_return_to_never_leaves_the_site(client, provider, return_to: str) -> None:
    r = await oauth_login(client, provider, return_to=return_to)
    assert r.status_code == 303, r.text
    assert_same_site(r.headers["location"])
    assert r.headers["location"] == "/", f"returnTo={return_to!r} must fall back to '/'"


async def test_return_to_keeps_plain_paths(client, provider) -> None:
    r = await oauth_login(client, provider, return_to="/events/3?tab=seats")
    assert_redirect(r, "/events/3?tab=seats")


# ------------------------------------------------------------------------------------- linking


async def _signed_in(client, email: str = "ana@example.com") -> None:
    await signup(client, email, "organiser")
    assert (await login(client, email)).status_code == 200


async def test_a_signed_in_user_links_github(api, client, provider, db_url) -> None:
    await _signed_in(client)
    r = await oauth_login(client, provider, github_id=2001, email="other@example.com", link=True)
    assert_redirect(r, "/settings?linked=github")
    assert await _accounts(db_url) == [("ana@example.com", "github", "2001")], (
        "a link ignores GitHub's email: the signed-in user just proved they control both"
    )
    async with browser(api) as other:
        r = await oauth_login(other, provider, github_id=2001, email="whatever@example.com")
        assert_redirect(r, "/")
        token = (await other.post("/auth/refresh")).json()["accessToken"]
        me = await other.get("/me", headers=bearer(token))
        assert me.json()["email"] == "ana@example.com", "GitHub now signs Ana in"
        assert me.json()["providers"] == ["github"], me.text


async def test_linking_needs_a_signed_in_user(client, provider, db_url) -> None:
    r = await client.get("/auth/oauth/github/start", params={"link": "true"})
    body = assert_problem(r, 401)
    assert body["type"] == PROBLEM_BASE + "sign-in-to-link", body
    await _signed_in(client)
    await client.post("/auth/logout")
    r = await client.get("/auth/oauth/github/start", params={"link": "true"})
    assert_problem(r, 401)
    assert await _accounts(db_url) == []


async def _link_start_with(client, token: str):
    client.cookies.clear()
    client.cookies.set("refresh_token", token, domain="ticketly.test", path="/auth")
    return await client.get("/auth/oauth/github/start", params={"link": "true"})


def _assert_refused(r, why: str) -> None:
    assert r.status_code == 401, f"link start with {why}: expected 401, got {r.status_code}"
    assert not any(c.startswith("__Host-oauth_flow=") for c in set_cookie_headers(r)), (
        f"link start with {why} must not start a flow"
    )


async def test_linking_needs_a_live_refresh_token(api, provider, db_url) -> None:
    async with browser(api) as ana:
        await _signed_in(ana)
        logged_out = refresh_cookie(ana) or ""
        await ana.post("/auth/logout")
        _assert_refused(await _link_start_with(ana, logged_out), "a logged-out refresh token")

        assert (await login(ana, "ana@example.com")).status_code == 200
        used = refresh_cookie(ana) or ""
        assert (await ana.post("/auth/refresh")).status_code == 200
        newest = refresh_cookie(ana) or ""
        _assert_refused(await _link_start_with(ana, used), "a used (rotated) refresh token")
        r = await _link_start_with(ana, newest)
        assert r.status_code in (302, 303, 307), f"the newest token may link: {r.status_code}"

        await fetch(db_url, "UPDATE refresh_tokens SET expires_at = now() - interval '1 minute'")
        _assert_refused(await _link_start_with(ana, newest), "an expired refresh token")

        assert (await login(ana, "ana@example.com")).status_code == 200
        stolen = refresh_cookie(ana) or ""
        assert (await ana.post("/auth/refresh")).status_code == 200
        latest = refresh_cookie(ana) or ""
        ana.cookies.clear()
        ana.cookies.set("refresh_token", stolen, domain="ticketly.test", path="/auth")
        assert (await ana.post("/auth/refresh")).status_code == 401  # reuse: family revoked
        _assert_refused(
            await _link_start_with(ana, latest), "a token of a family revoked for reuse"
        )
    assert await _accounts(db_url) == []


async def test_the_callback_checks_again_that_the_user_is_signed_in(api, provider, db_url) -> None:
    async with browser(api) as ana:
        await _signed_in(ana)
        provider.login_as(2001, "ana@example.com")
        callback = site_path(provider.approve(await start(ana, link=True)))
        assert (await ana.post("/auth/logout")).status_code in (200, 204)
        r = await ana.get(callback)
        body = assert_problem(r, 401)
        assert body["type"] == PROBLEM_BASE + "sign-in-to-link", (
            f"Ana logged out between the start and the callback: the link must fail, got {body}"
        )
        assert provider.token_requests == [], "refuse before the code is used"

        await _signed_in(ana, "kim@example.com")  # someone else signs in, in the same browser
        provider.login_as(2002, "kim@example.com")
        flow_callback = site_path(provider.approve(await start(ana, link=True)))
        assert (await login(ana, "ana@example.com")).status_code == 200  # now Ana's cookie
        r = await ana.get(flow_callback)
        assert_problem(r, 401)
    assert await _accounts(db_url) == [], "a link needs the user who started it, still signed in"


async def test_a_github_account_links_to_one_user_only(api, provider, db_url) -> None:
    async with browser(api) as kim, browser(api) as ana:
        r = await oauth_login(kim, provider, github_id=3001, email="kim@example.com")
        assert_redirect(r, "/")
        await _signed_in(ana)
        r = await oauth_login(ana, provider, github_id=3001, email="kim@example.com", link=True)
        assert_failed(r, "already-linked", page="/settings")
        r = await oauth_login(ana, provider, github_id=2001, email="ana@example.com", link=True)
        assert_redirect(r, "/settings?linked=github")
        r = await oauth_login(ana, provider, github_id=2002, email="ana@example.com", link=True)
        assert_failed(r, "already-linked", page="/settings")
    assert await _accounts(db_url) == [
        ("ana@example.com", "github", "2001"),
        ("kim@example.com", "github", "3001"),
    ]


async def test_a_link_flow_finishes_only_in_the_browser_that_started_it(
    api, provider, db_url
) -> None:
    async with browser(api) as ana, browser(api) as mallory:
        await _signed_in(ana)
        provider.login_as(4001, "mallory@example.com")
        callback = provider.approve(await start(mallory))  # Mallory's own sign-in flow
        # Mallory gets Ana's browser to open the callback of Mallory's GitHub account.
        assert_failed(await ana.get(site_path(callback)))
    assert await _accounts(db_url) == []


async def test_no_secret_is_stored_logged_or_sent(client, provider, db_url, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    r = await oauth_login(client, provider, return_to="/x")
    assert r.status_code == 303
    secrets_seen = [
        *provider.issued,  # GitHub's access token
        provider.token_requests[0]["form"]["code"],
        provider.token_requests[0]["form"]["code_verifier"],
        CLIENT_SECRET,
    ]
    stored = await database_text(db_url)
    logs = "\n".join(
        rec.getMessage()
        for rec in caplog.records
        if not rec.name.startswith("sqlalchemy")
        and not (rec.name.startswith("httpx") and "ticketly.test" in rec.getMessage())
    )
    sent = r.text + str(dict(r.headers))
    for value in secrets_seen:
        assert value not in stored, f"{value[:12]}... is stored in the database"
        assert value not in logs, f"{value[:12]}... is in the logs"
        assert value not in sent, f"{value[:12]}... was sent to the browser"
