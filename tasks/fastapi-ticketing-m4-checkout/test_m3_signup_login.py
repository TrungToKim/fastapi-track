"""Milestone 3: sign-up, password login, and logins that all cost the same."""

import asyncio
import logging

from conftest import (
    PASSWORD,
    assert_problem,
    bearer,
    browser,
    fetch,
    login,
    refresh_cookie,
    set_cookie_headers,
    signup,
)
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher


async def test_signup_stores_an_argon2id_hash(client, db_url: str) -> None:
    r = await client.post(
        "/auth/signup",
        json={"email": "  Ana@Example.COM ", "password": PASSWORD, "role": "organiser"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body == {
        "id": body["id"],
        "email": "ana@example.com",
        "role": "organiser",
        "emailVerified": False,
    }, body
    assert isinstance(body["id"], str)
    [row] = await fetch(db_url, "SELECT email, password_hash, email_verified FROM users")
    assert row["email"] == "ana@example.com", "store emails trimmed and lowercased"
    assert row["password_hash"].startswith("$argon2id$"), "hash passwords with Argon2id (pwdlib)"
    assert PASSWORD not in row["password_hash"]
    recommended = PasswordHash.recommended().hash("x")
    assert row["password_hash"].split("$")[:4] == recommended.split("$")[:4], (
        "use pwdlib's recommended Argon2id cost (PasswordHash.recommended())"
    )


async def test_signup_refuses_a_taken_email_whatever_its_case(client, db_url: str) -> None:
    await signup(client, "ana@example.com")
    r = await client.post(
        "/auth/signup", json={"email": "ANA@example.com", "password": PASSWORD, "role": "buyer"}
    )
    assert_problem(r, 409)
    assert (await fetch(db_url, "SELECT count(*) AS n FROM users"))[0]["n"] == 1


async def test_signups_at_the_same_moment_give_one_account(api, db_url: str) -> None:
    async with browser(api) as c:
        body = {"email": "same@example.com", "password": PASSWORD, "role": "buyer"}
        results = await asyncio.gather(*(c.post("/auth/signup", json=body) for _ in range(5)))
    codes = sorted(r.status_code for r in results)
    assert codes == [201, 409, 409, 409, 409], (
        f"5 sign-ups with one email at once: expected one 201 and four 409, got {codes}. Let the "
        "UNIQUE index decide and turn its IntegrityError into a 409."
    )


async def test_signup_input_is_validated(client, db_url: str) -> None:
    bad = [
        {"email": "ana@example.com", "password": "short", "role": "buyer"},
        {"email": "ana@example.com", "password": "x" * 257, "role": "buyer"},
        {"email": "not-an-email", "password": PASSWORD, "role": "buyer"},
        {"email": "ana@example.com", "password": PASSWORD, "role": "admin"},
    ]
    for body in bad:
        assert_problem(await client.post("/auth/signup", json=body), 400)
    assert (await fetch(db_url, "SELECT count(*) AS n FROM users"))[0]["n"] == 0


async def test_login_gives_an_access_token_and_a_refresh_cookie(client) -> None:
    await signup(client, "ana@example.com", "organiser")
    r = await login(client, " ANA@example.com")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"accessToken", "tokenType", "expiresIn"}, body
    assert body["tokenType"] == "Bearer" and body["expiresIn"] == 900, body
    me = await client.get("/me", headers=bearer(body["accessToken"]))
    assert me.status_code == 200, me.text
    assert me.json()["email"] == "ana@example.com" and me.json()["role"] == "organiser"
    [cookie] = [c for c in set_cookie_headers(r) if c.startswith("refresh_token=")]
    attributes = {part.strip().lower() for part in cookie.split(";")}
    for attribute in ["httponly", "secure", "samesite=lax", "path=/auth"]:
        assert attribute in attributes, f"the refresh cookie needs {attribute}: {cookie}"
    assert refresh_cookie(client), "the client must keep the refresh cookie"


async def test_every_failed_login_is_the_same_401(client, db_url: str) -> None:
    await signup(client, "ana@example.com")
    await fetch(
        db_url,
        "INSERT INTO users (email, password_hash, role, email_verified) "
        "VALUES ('kim@example.com', NULL, 'buyer', true)",
    )
    answers = []
    for email, password in [
        ("ana@example.com", "wrong password here"),
        ("nobody@example.com", PASSWORD),
        ("kim@example.com", PASSWORD),  # an account without a password (provider only)
    ]:
        r = await login(client, email, password)
        body = assert_problem(r, 401)
        answers.append((body["type"], body["title"], body["detail"]))
        assert "refresh_token=" not in " ".join(set_cookie_headers(r))
    assert len(set(answers)) == 1, (
        f"an unknown email, a wrong password and an account without a password must get the "
        f"same answer, or it tells an attacker which emails have accounts: {answers}"
    )


async def test_every_failed_login_runs_exactly_one_real_password_check(
    client, db_url: str, monkeypatch
) -> None:
    await signup(client, "ana@example.com")
    await fetch(
        db_url,
        "INSERT INTO users (email, password_hash, role, email_verified) "
        "VALUES ('kim@example.com', NULL, 'buyer', true)",
    )
    [ana] = await fetch(db_url, "SELECT password_hash FROM users WHERE email = 'ana@example.com'")
    # "$argon2id$v=19$m=65536,t=3,p=4": the cost settings, everything before the salt.
    real_cost = "$".join(ana["password_hash"].split("$")[:4])
    calls: list[str] = []
    real_verify = Argon2Hasher.verify

    def counting_verify(self, password, hash):  # type: ignore[no-untyped-def]
        calls.append(hash if isinstance(hash, str) else hash.decode())
        return real_verify(self, password, hash)

    monkeypatch.setattr(Argon2Hasher, "verify", counting_verify)
    for email in ["ana@example.com", "nobody@example.com", "kim@example.com"]:
        calls.clear()
        await login(client, email, "wrong password here")
        assert len(calls) == 1, (
            f"login as {email}: {len(calls)} password checks. Check a dummy hash when there is no "
            "user or no password, so every failure takes the same time."
        )
        cost = "$".join(calls[0].split("$")[:4])
        assert cost == real_cost, (
            f"login as {email}: the checked hash uses {cost}, a real password hash {real_cost}. "
            "A cheaper dummy hash answers faster and gives away which emails have accounts."
        )


async def test_passwords_never_reach_the_logs(client, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    await signup(client, "ana@example.com")
    await login(client, "ana@example.com")
    await login(client, "ana@example.com", "another secret password")
    logged = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    assert PASSWORD not in logged and "another secret password" not in logged
