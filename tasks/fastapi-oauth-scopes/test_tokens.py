"""TODO 2: the dependency trusts only valid tokens, and checks the user as they are today."""

import base64
import json
from datetime import UTC, datetime, timedelta

import jwt
from conftest import JWT_SECRET, bearer, error_code, fetch, login, signup, token_for

EVENT = {"title": "Jazz", "starts_at": "2027-05-01T20:00:00+00:00", "seats_total": 80}


def forge(claims: dict, key: str = JWT_SECRET, alg: str = "HS256") -> str:
    return jwt.encode(claims, key, algorithm=alg)


def claims_for(user_id: int, **changes) -> dict:
    now = datetime.now(UTC)
    base = {
        "sub": str(user_id),
        "scope": "events:read events:write reports:read",
        "iss": "https://tickets.example",
        "aud": "tickets-api",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    base.update(changes)
    return {k: v for k, v in base.items() if v is not None}


def unsigned(claims: dict) -> str:
    def b64(d: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(d, default=str).encode()).rstrip(b"=").decode()

    claims = {k: int(v.timestamp()) if isinstance(v, datetime) else v for k, v in claims.items()}
    return f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(claims)}."


async def test_forged_and_broken_tokens_are_401(client) -> None:
    uid = await signup(client, "olu@example.com", "organiser")
    old = datetime.now(UTC) - timedelta(hours=1)
    bad = {
        "signed with another key": forge(claims_for(uid), "another-key-" + "x" * 40),
        "alg none": unsigned(claims_for(uid)),
        "expired": forge(claims_for(uid, iat=old, exp=old + timedelta(minutes=5))),
        "for another audience": forge(claims_for(uid, aud="billing-api")),
        "from another issuer": forge(claims_for(uid, iss="https://evil.example")),
        "without exp": forge(claims_for(uid, exp=None)),
        "without aud": forge(claims_for(uid, aud=None)),
    }
    for why, token in bad.items():
        r = await client.get("/events", headers=bearer(token))
        assert r.status_code == 401, f"a token {why} must get 401, got {r.status_code}"


async def test_a_deleted_user_is_401(client, api, db_url) -> None:
    uid = await signup(client, "bea@example.com", "buyer")
    token = token_for(api, uid, ["events:read"])
    await fetch(db_url, "DELETE FROM users WHERE id = $1", uid)
    r = await client.get("/events", headers=bearer(token))
    assert r.status_code == 401, r.text


async def test_a_demoted_organisers_old_token_loses_organiser_routes(client, db_url) -> None:
    await signup(client, "olu@example.com", "organiser")
    token = (await login(client, "olu@example.com")).json()["access_token"]
    assert (await client.post("/events", json=EVENT, headers=bearer(token))).status_code == 201
    await fetch(db_url, "UPDATE users SET role = 'buyer' WHERE email = 'olu@example.com'")
    r = await client.post("/events", json=EVENT, headers=bearer(token))
    assert r.status_code == 403 and error_code(r) == "insufficient_scope", (
        "the token still says events:write, but the user is a buyer now: the role is checked "
        f"on every request ({r.status_code})"
    )
    assert (await client.get("/events", headers=bearer(token))).status_code == 200


async def test_a_read_only_login_can_read_but_not_write(client) -> None:
    await signup(client, "olu@example.com", "organiser")
    token = (await login(client, "olu@example.com", "events:read")).json()["access_token"]
    assert (await client.get("/events", headers=bearer(token))).status_code == 200
    r = await client.post("/events", json=EVENT, headers=bearer(token))
    assert r.status_code == 403, r.text


async def test_scopes_do_not_replace_ownership(client, api) -> None:
    ana = await signup(client, "ana@example.com", "organiser")
    ben = await signup(client, "ben@example.com", "organiser")
    full = ["events:read", "events:write", "reports:read"]
    r = await client.post("/events", json=EVENT, headers=bearer(token_for(api, ana, full)))
    assert r.status_code == 201, r.text
    event_id = r.json()["id"]
    for method, path in [("DELETE", f"/events/{event_id}"), ("GET", f"/events/{event_id}/sales")]:
        r = await client.request(method, path, headers=bearer(token_for(api, ben, full)))
        assert r.status_code == 403 and error_code(r) == "not_owner", (method, r.text)
