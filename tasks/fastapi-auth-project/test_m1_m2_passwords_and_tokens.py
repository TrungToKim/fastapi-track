"""Milestones 1 and 2: Argon2id passwords, sign-up, password login, and the access token."""

import base64
import json
from datetime import UTC, datetime, timedelta

import jwt
from conftest import (
    JWT_SECRET,
    PASSWORD,
    access_token,
    bearer,
    error_code,
    fetch,
    password_login,
    signup,
)
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher


async def test_signup_stores_an_argon2id_hash(client, db_url) -> None:
    r = await client.post(
        "/auth/signup",
        json={"email": "  Ana@Example.COM ", "password": PASSWORD, "role": "organiser"},
    )
    assert r.status_code == 201, r.text
    assert r.json() == {"id": r.json()["id"], "email": "ana@example.com", "role": "organiser"}
    [row] = await fetch(db_url, "SELECT password_hash, email_verified FROM users")
    stored = row["password_hash"]
    assert stored.startswith("$argon2id$"), (
        f"hash passwords with Argon2id (pwdlib), got {stored[:12]}"
    )
    assert PasswordHash.recommended().verify(PASSWORD, stored)
    assert row["email_verified"] is False, "a password sign-up has not proved it owns the email"


async def test_the_same_password_gets_a_new_salt(client, db_url) -> None:
    await signup(client, "ana@example.com")
    await signup(client, "ben@example.com")
    hashes = {r["password_hash"] for r in await fetch(db_url, "SELECT password_hash FROM users")}
    assert len(hashes) == 2


async def test_signup_rules(client) -> None:
    await signup(client, "ana@example.com")
    r = await client.post("/auth/signup", json={"email": "ANA@example.com", "password": PASSWORD})
    assert r.status_code == 409 and error_code(r) == "email_taken", r.text
    r = await client.post("/auth/signup", json={"email": "c@example.com", "password": "short"})
    assert r.status_code == 422, r.text


async def test_an_oidc_only_account_keeps_its_email(client, db_url) -> None:
    await fetch(
        db_url,
        "INSERT INTO users (email, password_hash, role, email_verified) "
        "VALUES ('kim@example.com', NULL, 'buyer', true)",
    )
    r = await client.post("/auth/signup", json={"email": "kim@example.com", "password": PASSWORD})
    assert r.status_code == 409 and error_code(r) == "email_taken", r.text
    [row] = await fetch(db_url, "SELECT password_hash FROM users")
    assert row["password_hash"] is None, "the existing account must stay as it was"


async def test_login_gives_one_answer_for_every_failure(client, db_url) -> None:
    await signup(client, "ana@example.com")
    await fetch(
        db_url,
        "INSERT INTO users (email, password_hash, role, email_verified) "
        "VALUES ('kim@example.com', NULL, 'buyer', true)",
    )
    answers = []
    for email, password in [
        ("ana@example.com", "wrong password!"),
        ("nobody@example.com", PASSWORD),
        ("kim@example.com", PASSWORD),  # no password: logs in with the provider only
    ]:
        r = await client.post("/auth/token", data={"username": email, "password": password})
        assert r.status_code == 401, f"{email}: {r.status_code} {r.text}"
        assert r.headers.get("www-authenticate", "").startswith("Bearer")
        answers.append(r.json())
    assert all(a == answers[0] for a in answers), (
        f"the three failures must look the same: {answers}"
    )
    assert error_code(r) == "invalid_credentials"


async def test_login_succeeds_with_the_right_password(client) -> None:
    uid = await signup(client, "ana@example.com")
    r = await password_login(client, "ANA@example.com ")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == 900
    me = await client.get("/users/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200 and me.json()["id"] == uid, me.text


async def test_the_access_token_claims(client) -> None:
    uid = await signup(client, "ana@example.com", "organiser")
    token = await access_token(client, "ana@example.com")
    assert jwt.get_unverified_header(token)["alg"] == "HS256"
    claims = jwt.decode(
        token,
        JWT_SECRET,
        algorithms=["HS256"],
        audience="tickets-api",
        issuer="https://tickets.example",
        options={"require": ["exp", "iat", "sub", "iss", "aud"]},
    )
    assert claims["sub"] == str(uid)
    assert claims["scope"].split() == ["events:write", "reports:read", "venues:write"]
    assert claims["exp"] - claims["iat"] == 15 * 60, "access tokens live 15 minutes"


def _claims(uid: int, **changes) -> dict:
    now = datetime.now(UTC)
    c = {
        "sub": str(uid),
        "scope": "bookings:read bookings:write",
        "iss": "https://tickets.example",
        "aud": "tickets-api",
        "iat": now,
        "exp": now + timedelta(minutes=5),
        **changes,
    }
    return {k: v for k, v in c.items() if v is not None}


def _unsigned(claims: dict) -> str:
    def b64(d: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()

    c = {k: int(v.timestamp()) if isinstance(v, datetime) else v for k, v in claims.items()}
    return f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(c)}."


async def test_forged_and_broken_access_tokens_are_refused(client) -> None:
    uid = await signup(client, "ana@example.com")
    past = datetime.now(UTC) - timedelta(hours=2)
    soon = datetime.now(UTC) + timedelta(hours=1)
    bad = {
        "signed with another key": jwt.encode(_claims(uid), "x" * 48, algorithm="HS256"),
        "alg none": _unsigned(_claims(uid)),
        "expired": jwt.encode(
            _claims(uid, iat=past, exp=past + timedelta(minutes=15)), JWT_SECRET, algorithm="HS256"
        ),
        "issued in the future": jwt.encode(_claims(uid, iat=soon), JWT_SECRET, algorithm="HS256"),
        "without exp": jwt.encode(_claims(uid, exp=None), JWT_SECRET, algorithm="HS256"),
        "without iat": jwt.encode(_claims(uid, iat=None), JWT_SECRET, algorithm="HS256"),
        "for another audience": jwt.encode(
            _claims(uid, aud="other"), JWT_SECRET, algorithm="HS256"
        ),
        "without aud": jwt.encode(_claims(uid, aud=None), JWT_SECRET, algorithm="HS256"),
        "from another issuer": jwt.encode(
            _claims(uid, iss="https://evil.example"), JWT_SECRET, algorithm="HS256"
        ),
        "garbage": "not-a-token",
    }
    for why, token in bad.items():
        r = await client.get("/users/me", headers=bearer(token))
        assert r.status_code == 401, f"an access token {why}: got {r.status_code}"


async def test_a_deleted_users_token_is_refused(client, db_url) -> None:
    await signup(client, "ana@example.com")
    token = await access_token(client, "ana@example.com")
    await fetch(db_url, "DELETE FROM users")
    assert (await client.get("/users/me", headers=bearer(token))).status_code == 401


async def test_every_failed_login_runs_exactly_one_password_check(
    client, db_url, monkeypatch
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
    real_verify = Argon2Hasher.verify  # used by PasswordHash.verify and verify_and_update

    def counting_verify(self, password, hash):  # type: ignore[no-untyped-def]
        calls.append(hash if isinstance(hash, str) else hash.decode())
        return real_verify(self, password, hash)

    monkeypatch.setattr(Argon2Hasher, "verify", counting_verify)
    for email in ["ana@example.com", "nobody@example.com", "kim@example.com"]:
        calls.clear()
        await client.post("/auth/token", data={"username": email, "password": "wrong password!"})
        assert len(calls) == 1, (
            f"login as {email}: {len(calls)} password checks. Check a dummy hash when there is no "
            "user or no password, so every failure takes the same time."
        )
        cost = "$".join(calls[0].split("$")[:4])
        assert cost == real_cost, (
            f"login as {email}: the checked hash uses {cost}, a real password hash {real_cost}. "
            "A cheaper dummy hash answers faster and gives away which emails have accounts: make "
            "it with the same hasher as real passwords."
        )
