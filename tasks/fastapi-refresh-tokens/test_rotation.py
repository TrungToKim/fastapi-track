"""TODO 3: rotation. Every refresh gives a new token and uses up the old one."""

import jwt
from conftest import (
    JWT_SECRET,
    error_code,
    family_rows,
    fetch,
    login,
    refresh,
    sha256_hex,
    signup,
)


async def test_refresh_gives_a_new_pair_in_the_same_family(client, db_url) -> None:
    user_id = await signup(client)
    old = (await login(client))["refresh_token"]
    r = await refresh(client, old)
    assert r.status_code == 200, r.text
    body = r.json()
    new = body["refresh_token"]
    assert new != old, "rotation must issue a new refresh token"
    claims = jwt.decode(
        body["access_token"], JWT_SECRET, algorithms=["HS256"], audience="tickets-api"
    )
    assert claims["sub"] == str(user_id)
    rows = await family_rows(db_url, old)
    assert [r["token_hash"] for r in rows] == [sha256_hex(old), sha256_hex(new)], (
        "the new token must be stored (as its hash) in the same family as the old one"
    )
    assert rows[0]["used_at"] is not None, "the old token must be marked used (used_at)"
    assert rows[1]["used_at"] is None and rows[1]["revoked_at"] is None


async def test_the_new_token_works_and_the_chain_goes_on(client, db_url) -> None:
    await signup(client)
    token = (await login(client))["refresh_token"]
    first = token
    for i in range(5):
        r = await refresh(client, token)
        assert r.status_code == 200, f"rotation {i + 1}: {r.status_code} {r.text}"
        token = r.json()["refresh_token"]
    rows = await family_rows(db_url, first)
    assert len(rows) == 6, f"one family of 6 tokens expected, found {len(rows)}"
    assert sum(r["used_at"] is not None for r in rows) == 5
    assert rows[-1]["token_hash"] == sha256_hex(token) and rows[-1]["used_at"] is None


async def test_the_new_token_expires_later_than_the_old(client, db_url) -> None:
    await signup(client)
    old = (await login(client))["refresh_token"]
    await fetch(
        db_url,
        "UPDATE refresh_tokens SET expires_at = now() + interval '1 hour' WHERE token_hash = $1",
        sha256_hex(old),
    )
    new = (await refresh(client, old)).json()["refresh_token"]
    rows = await family_rows(db_url, old)
    assert rows[1]["token_hash"] == sha256_hex(new)
    assert (rows[1]["expires_at"] - rows[0]["expires_at"]).days >= 13, (
        "a rotated token gets a fresh refresh_token_days lifetime"
    )


async def test_an_expired_token_is_refused_and_not_rotated(client, db_url) -> None:
    await signup(client)
    token = (await login(client))["refresh_token"]
    await fetch(
        db_url,
        "UPDATE refresh_tokens SET expires_at = now() - interval '1 second' WHERE token_hash = $1",
        sha256_hex(token),
    )
    r = await refresh(client, token)
    assert r.status_code == 401 and error_code(r) == "invalid_refresh_token", r.text
    assert r.headers.get("www-authenticate", "").startswith("Bearer")
    rows = await fetch(db_url, "SELECT id FROM refresh_tokens")
    assert len(rows) == 1, "no new token may be stored"


async def test_unknown_tokens_are_refused(client, db_url) -> None:
    await signup(client)
    real = (await login(client))["refresh_token"]
    for fake in ["x" * 43, real[:-1] + ("A" if real[-1] != "A" else "B"), sha256_hex(real)]:
        r = await refresh(client, fake)
        assert r.status_code == 401 and error_code(r) == "invalid_refresh_token", (fake, r.text)
    rows = await family_rows(db_url, real)
    assert rows[0]["revoked_at"] is None and rows[0]["used_at"] is None, (
        "a wrong token must not touch the real one"
    )


async def test_a_refresh_token_is_not_an_access_token(client) -> None:
    await signup(client)
    token = (await login(client))["refresh_token"]
    r = await client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
