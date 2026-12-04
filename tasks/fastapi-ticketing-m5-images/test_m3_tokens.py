"""Milestone 3: access tokens are checked fully; refresh tokens rotate, and a reused one revokes
its family."""

import asyncio
import base64
import json
import re
from datetime import UTC, datetime, timedelta

import jwt
from conftest import (
    JWT_SECRET,
    access_token,
    assert_problem,
    bearer,
    browser,
    database_text,
    fetch,
    login,
    refresh_cookie,
    sha256_hex,
    signup,
)


async def _me(client, token: str):
    return await client.get("/me", headers=bearer(token))


async def _logged_in(client, email: str = "ana@example.com", role: str = "buyer") -> str:
    user = await signup(client, email, role)
    r = await login(client, email)
    assert r.status_code == 200, r.text
    return user["id"]


def _unsigned(claims: dict) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'none', 'typ': 'JWT'})}.{part(claims)}."


async def test_bad_access_tokens_are_401(client) -> None:
    user_id = await _logged_in(client)
    now = datetime.now(UTC)
    good = {
        "sub": user_id,
        "iss": "https://ticketly.example",
        "aud": "ticketly-api",
        "iat": now,
        "exp": now + timedelta(minutes=15),
    }
    assert (await _me(client, access_token(user_id))).status_code == 200
    bad = {
        "expired": access_token(user_id, issued=now - timedelta(hours=2)),
        "other key": jwt.encode(good, "another-secret-" + "x" * 40, algorithm="HS256"),
        "wrong audience": jwt.encode({**good, "aud": "other-api"}, JWT_SECRET, algorithm="HS256"),
        "wrong issuer": jwt.encode({**good, "iss": "https://evil"}, JWT_SECRET, algorithm="HS256"),
        "no exp": jwt.encode(
            {k: v for k, v in good.items() if k != "exp"}, JWT_SECRET, algorithm="HS256"
        ),
        "alg none": _unsigned(
            {**good, "iat": int(now.timestamp()), "exp": int(now.timestamp()) + 900}
        ),
        "garbage": "not.a.token",
    }
    for name, token in bad.items():
        r = await _me(client, token)
        assert_problem(r, 401)
        assert r.headers.get("www-authenticate", "").startswith("Bearer"), (name, r.headers)
    r = await client.get("/me")
    assert_problem(r, 401)


async def test_the_role_comes_from_the_database_not_the_token(client, db_url: str) -> None:
    await _logged_in(client, "olu@example.com", "organiser")
    headers = bearer((await login(client, "olu@example.com")).json()["accessToken"])
    venue = await client.post("/venues", json={"name": "Hall", "city": "Pune"}, headers=headers)
    assert venue.status_code == 201, venue.text
    await fetch(db_url, "UPDATE users SET role = 'buyer' WHERE email = 'olu@example.com'")
    r = await client.post("/venues", json={"name": "Hall 2", "city": "Pune"}, headers=headers)
    assert_problem(r, 403)
    await fetch(db_url, "DELETE FROM venues")
    await fetch(db_url, "DELETE FROM users WHERE email = 'olu@example.com'")
    assert_problem(await client.get("/me", headers=headers), 401)


async def test_refresh_rotates_the_token(client) -> None:
    await _logged_in(client)
    first = refresh_cookie(client)
    assert first and re.fullmatch(r"[A-Za-z0-9_-]{43,}", first), (
        f"a refresh token is 32+ random bytes, URL-safe (secrets.token_urlsafe(32)): {first!r}"
    )
    r = await client.post("/auth/refresh")
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"accessToken", "tokenType", "expiresIn"}
    assert (await _me(client, r.json()["accessToken"])).status_code == 200
    second = refresh_cookie(client)
    assert second and second != first, "every refresh sets a new refresh cookie"
    r = await client.post("/auth/refresh")
    assert r.status_code == 200, r.text


async def test_a_reused_refresh_token_revokes_the_family(api) -> None:
    async with browser(api) as owner, browser(api) as thief:
        await _logged_in(owner)
        stolen = refresh_cookie(owner)
        assert (await owner.post("/auth/refresh")).status_code == 200  # owner rotates
        thief.cookies.set("refresh_token", stolen or "", domain="ticketly.test", path="/auth")
        assert_problem(await thief.post("/auth/refresh"), 401)
        r = await owner.post("/auth/refresh")
        assert_problem(r, 401)  # the newest token of the family is revoked too


async def test_logout_revokes_the_family_and_clears_the_cookie(client) -> None:
    await _logged_in(client)
    token = refresh_cookie(client)
    r = await client.post("/auth/logout")
    assert r.status_code == 204, r.text
    assert refresh_cookie(client) is None, "logout clears the refresh cookie"
    client.cookies.set("refresh_token", token or "", domain="ticketly.test", path="/auth")
    assert_problem(await client.post("/auth/refresh"), 401)
    assert (await client.post("/auth/logout")).status_code == 204, "logging out twice is fine"


async def test_no_cookie_or_a_made_up_cookie_is_401(client) -> None:
    assert_problem(await client.post("/auth/refresh"), 401)
    client.cookies.set("refresh_token", "x" * 43, domain="ticketly.test", path="/auth")
    assert_problem(await client.post("/auth/refresh"), 401)


async def test_only_hashes_of_refresh_tokens_are_stored(client, db_url: str) -> None:
    await _logged_in(client)
    first = refresh_cookie(client) or ""
    await client.post("/auth/refresh")
    second = refresh_cookie(client) or ""
    stored = await database_text(db_url)
    for token in [first, second]:
        assert token not in stored, "store only the SHA-256 of a refresh token, never the token"
    assert sha256_hex(second) in stored, "store the SHA-256 (hex) of each refresh token"


async def test_the_refresh_token_is_not_an_access_token(client) -> None:
    await _logged_in(client)
    token = refresh_cookie(client) or ""
    assert_problem(await _me(client, token), 401)
    await client.post("/auth/logout")
    assert_problem(await _me(client, token), 401)


async def test_refreshes_at_the_same_moment_have_one_winner(api) -> None:
    for round_ in range(3):
        async with browser(api) as c:
            email = f"race{round_}@example.com"
            await _logged_in(c, email)
            token = refresh_cookie(c) or ""
            clients = [browser(api) for _ in range(8)]
            for other in clients:
                other.cookies.set("refresh_token", token, domain="ticketly.test", path="/auth")
            try:
                results = await asyncio.gather(*(o.post("/auth/refresh") for o in clients))
            finally:
                for other in clients:
                    await other.aclose()
        codes = sorted(r.status_code for r in results)
        assert codes == [200] + [401] * 7, (
            f"8 refreshes with one token at the same moment: expected one 200, got {codes}. Lock "
            "the token's row (SELECT ... FOR UPDATE) so the second request sees it used."
        )
