"""Milestone 3: rotating refresh tokens in an HttpOnly cookie."""

import asyncio
import re

from conftest import (
    bearer,
    browser,
    database_text,
    error_code,
    fetch,
    password_login,
    refresh,
    refresh_cookie,
    sha256_hex,
    signup,
)


async def logged_in(client, email: str = "ana@example.com", role: str = "buyer") -> str:
    await signup(client, email, role)
    r = await password_login(client, email)
    assert r.status_code == 200, r.text
    token = refresh_cookie(client)
    assert token, "the login must set the refresh_token cookie"
    return token


async def test_login_sets_a_safe_refresh_cookie(client) -> None:
    await signup(client)
    r = await password_login(client)
    assert r.status_code == 200, r.text
    assert "refresh_token" not in r.json(), "the refresh token goes in the cookie, not the body"
    cookie = r.headers.get("set-cookie", "")
    attrs = {a.strip().split("=")[0].lower(): a.strip() for a in cookie.split(";")}
    assert cookie.startswith("refresh_token="), cookie
    assert "httponly" in attrs and "secure" in attrs, cookie
    assert attrs.get("samesite", "").lower() == "samesite=strict", cookie
    assert attrs.get("path") == "Path=/auth", cookie
    assert attrs.get("max-age") == f"Max-Age={14 * 86400}", cookie
    token = refresh_cookie(client) or ""
    assert re.fullmatch(r"[A-Za-z0-9_-]{43,}", token), (
        f"the refresh token must be new_token(): 32+ random bytes, URL-safe (got {token[:20]}...)"
    )


async def test_a_refresh_token_is_never_an_access_token(client) -> None:
    tokens = {}
    for email, role in [("olu@example.com", "organiser"), ("bea@example.com", "buyer")]:
        await signup(client, email, role)
        assert (await password_login(client, email)).status_code == 200
        tokens[role] = refresh_cookie(client)
    routes = [
        ("organiser", "GET", "/users/me", None),
        ("organiser", "POST", "/venues", {"name": "X", "city": "Y", "capacity": 5}),
        ("buyer", "GET", "/users/me", None),
        ("buyer", "GET", "/me/bookings", None),
    ]

    async def check(when: str) -> None:
        for role, method, path, body in routes:
            r = await client.request(method, path, json=body, headers=bearer(tokens[role]))
            assert r.status_code == 401, (
                f"{when}: the {role}'s refresh token sent as a Bearer token to {method} {path} "
                f"got {r.status_code}. A refresh token must never work as an access token."
            )

    await check("before logout")
    await client.post("/auth/logout")
    await check("after logout")


async def test_only_the_hash_is_stored(client, db_url) -> None:
    token = await logged_in(client)
    [row] = await fetch(db_url, "SELECT token_hash FROM refresh_tokens")
    assert row["token_hash"] == sha256_hex(token)
    assert token not in await database_text(db_url)


async def test_refresh_rotates(client, db_url) -> None:
    old = await logged_in(client)
    r = await refresh(client)
    assert r.status_code == 200, r.text
    new = refresh_cookie(client)
    assert new and new != old, "a refresh must set a new refresh cookie"
    me = await client.get("/users/me", headers=bearer(r.json()["access_token"]))
    assert me.status_code == 200, me.text
    assert r.json()["scope"] == "bookings:read bookings:write"
    rows = await fetch(db_url, "SELECT family_id, used_at FROM refresh_tokens ORDER BY id")
    assert len(rows) == 2 and rows[0]["family_id"] == rows[1]["family_id"]
    assert rows[0]["used_at"] is not None and rows[1]["used_at"] is None


async def test_no_cookie_is_401(client) -> None:
    r = await refresh(client)
    assert r.status_code == 401 and error_code(r) == "invalid_refresh_token", r.text


async def test_an_expired_refresh_token_is_401(client, db_url) -> None:
    await logged_in(client)
    await fetch(db_url, "UPDATE refresh_tokens SET expires_at = now() - interval '1 second'")
    r = await refresh(client)
    assert r.status_code == 401 and error_code(r) == "invalid_refresh_token", r.text


async def test_a_reused_token_revokes_the_family(api, client, db_url) -> None:
    stolen = await logged_in(client)
    assert (await refresh(client)).status_code == 200  # the owner rotates
    async with browser(api) as thief:
        thief.cookies.set("refresh_token", stolen, domain="tickets.test", path="/auth")
        r = await refresh(thief)
        assert r.status_code == 401, f"a used refresh token must not work again: {r.status_code}"
    r = await refresh(client)
    assert r.status_code == 401, "after a reuse the owner's newest token is revoked too"
    rows = await fetch(db_url, "SELECT revoked_at FROM refresh_tokens")
    assert all(row["revoked_at"] is not None for row in rows)


async def test_concurrent_refreshes_have_one_winner(api, client) -> None:
    token = await logged_in(client)
    browsers = [browser(api) for _ in range(8)]
    try:
        for b in browsers:
            b.cookies.set("refresh_token", token, domain="tickets.test", path="/auth")
        results = await asyncio.gather(*(refresh(b) for b in browsers))
    finally:
        for b in browsers:
            await b.aclose()
    codes = sorted(r.status_code for r in results)
    assert codes.count(200) == 1, f"8 refreshes with one token at once: {codes}"


async def test_logout_revokes_and_clears_the_cookie(client, db_url) -> None:
    await logged_in(client)
    r = await client.post("/auth/logout")
    assert r.status_code == 204, r.text
    assert 'refresh_token=""' in r.headers.get("set-cookie", "") or "Max-Age=0" in r.headers.get(
        "set-cookie", ""
    ), "logout must clear the cookie"
    rows = await fetch(db_url, "SELECT revoked_at FROM refresh_tokens")
    assert rows and all(row["revoked_at"] is not None for row in rows)


async def test_rotation_keeps_the_login_scopes_but_never_more_than_the_role(client, db_url) -> None:
    await signup(client, "olu@example.com", "organiser")
    r = await password_login(client, "olu@example.com", scope="events:write")
    assert r.status_code == 200 and r.json()["scope"] == "events:write", r.text
    r = await refresh(client)
    assert r.json()["scope"] == "events:write", "a refresh keeps the scopes of the login"
    await fetch(db_url, "UPDATE users SET role = 'buyer'")
    r = await refresh(client)
    assert r.status_code == 200, r.text
    assert r.json()["scope"] == "", (
        f"a demoted organiser's refresh can't keep events:write: {r.text}"
    )
