"""TODO 1: which scopes a login gets."""

from conftest import bearer, error_code, login, signup

BUYER = ["bookings:read", "bookings:write", "events:read"]
ORGANISER = ["events:read", "events:write", "reports:read"]


async def granted(client, email: str, scope: str | None = None) -> list[str]:
    r = await login(client, email, scope)
    assert r.status_code == 200, r.text
    body = r.json()
    me = await client.get("/users/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200, me.text
    assert sorted(me.json()["scopes"]) == sorted(body["scope"].split()), (
        "the `scope` in the token response must be the token's scopes"
    )
    return sorted(body["scope"].split())


async def test_no_scope_requested_gives_every_scope_of_the_role(client) -> None:
    await signup(client, "bea@example.com", "buyer")
    await signup(client, "olu@example.com", "organiser")
    assert await granted(client, "bea@example.com") == BUYER
    assert await granted(client, "olu@example.com") == ORGANISER


async def test_a_login_can_ask_for_fewer_scopes(client) -> None:
    await signup(client, "olu@example.com", "organiser")
    assert await granted(client, "olu@example.com", "reports:read") == ["reports:read"]
    assert await granted(client, "olu@example.com", "events:read reports:read") == [
        "events:read",
        "reports:read",
    ]


async def test_a_login_never_gets_more_than_the_role_allows(client) -> None:
    await signup(client, "bea@example.com", "buyer")
    got = await granted(client, "bea@example.com", "events:write reports:read bookings:write")
    assert got == ["bookings:write"], f"a buyer must not get organiser scopes: {got}"


async def test_unknown_scopes_are_left_out(client) -> None:
    await signup(client, "bea@example.com", "buyer")
    assert await granted(client, "bea@example.com", "admin events:read *") == ["events:read"]


async def test_nothing_grantable_is_invalid_scope(client) -> None:
    await signup(client, "bea@example.com", "buyer")
    r = await login(client, "bea@example.com", "events:write admin")
    assert r.status_code == 400 and error_code(r) == "invalid_scope", r.text
