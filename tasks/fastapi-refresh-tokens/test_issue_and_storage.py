"""TODO 1 and 2: logging in starts a family; only the token's hash is stored."""

import re

from conftest import PASSWORD, database_text, error_code, fetch, login, sha256_hex, signup


async def test_login_returns_an_access_token_and_a_refresh_token(client) -> None:
    user_id = await signup(client)
    body = await login(client)
    assert body["token_type"] == "bearer"
    me = await client.get("/users/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and me.json()["id"] == user_id, me.text
    token = body["refresh_token"]
    assert isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{43,}", token), (
        f"the refresh token must be 32+ random bytes as URL-safe text, got {token!r}"
    )


async def test_refresh_tokens_are_random(client) -> None:
    await signup(client)
    tokens = {(await login(client))["refresh_token"] for _ in range(5)}
    assert len(tokens) == 5, "every login must get a new random refresh token"


async def test_every_login_starts_its_own_family(client, db_url) -> None:
    await signup(client)
    a, b = (await login(client))["refresh_token"], (await login(client))["refresh_token"]
    rows = await fetch(
        db_url, "SELECT family_id, token_hash, used_at, revoked_at FROM refresh_tokens"
    )
    assert len(rows) == 2, f"two logins must store two rows, found {len(rows)}"
    by_hash = {r["token_hash"]: r for r in rows}
    assert by_hash.keys() == {sha256_hex(a), sha256_hex(b)}, (
        "token_hash must be the SHA-256 of the token as 64 lowercase hex characters"
    )
    assert by_hash[sha256_hex(a)]["family_id"] != by_hash[sha256_hex(b)]["family_id"], (
        "two logins (two devices) must be two families"
    )
    assert all(r["used_at"] is None and r["revoked_at"] is None for r in rows)


async def test_expiry_is_refresh_token_days_from_now(client, db_url) -> None:
    await signup(client)
    token = (await login(client))["refresh_token"]
    [row] = await fetch(
        db_url,
        "SELECT EXTRACT(EPOCH FROM expires_at - now()) AS left FROM refresh_tokens "
        "WHERE token_hash = $1",
        sha256_hex(token),
    )
    days = float(row["left"]) / 86400
    assert 13.9 < days <= 14.0, (
        f"a new refresh token must expire in refresh_token_days (14), not {days:.2f}"
    )


async def test_the_token_itself_is_stored_nowhere(client, db_url) -> None:
    await signup(client)
    token = (await login(client))["refresh_token"]
    rotated = (await client.post("/auth/refresh", json={"refresh_token": token})).json()
    everything = await database_text(db_url)
    for t in (token, rotated.get("refresh_token", "")):
        assert t, "refresh failed"
        assert t not in everything, "a refresh token was found in the database: store only its hash"
        assert t[:20] not in everything, "part of a refresh token was found in the database"


async def test_a_wrong_password_issues_nothing(client, db_url) -> None:
    await signup(client)
    wrong = {"username": "ana@example.com", "password": "nope" * 4}
    r = await client.post("/auth/token", data=wrong)
    assert r.status_code == 401 and error_code(r) == "invalid_credentials", r.text
    r = await client.post("/auth/token", data={"username": "bob@example.com", "password": PASSWORD})
    assert r.status_code == 401 and error_code(r) == "invalid_credentials", r.text
    assert await fetch(db_url, "SELECT id FROM refresh_tokens") == []
