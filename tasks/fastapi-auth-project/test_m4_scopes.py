"""Milestone 4: organiser and buyer scopes on every route."""

from dataclasses import dataclass
from typing import Any

import pytest
from conftest import PASSWORD, bearer, challenge_params, error_code, fetch, signup, token_for

ROLE_SCOPES = {
    "organiser": {"venues:write", "events:write", "reports:read"},
    "buyer": {"bookings:read", "bookings:write"},
}


@dataclass
class Route:
    method: str
    path: str
    needs: set[str]
    role: str
    ok: int
    body: dict[str, Any] | None = None


PROTECTED = [
    Route(
        "POST",
        "/venues",
        {"venues:write"},
        "organiser",
        201,
        {"name": "Red Room", "city": "Pune", "capacity": 10},
    ),
    Route(
        "POST",
        "/events",
        {"events:write"},
        "organiser",
        201,
        {
            "title": "Jazz",
            "venue_id": 0,
            "starts_at": "2027-05-01T20:00:00+00:00",
            "seats": [{"label": "B1", "price_cents": 900}],
        },
    ),
    Route("GET", "/events/{event}/sales", {"events:write", "reports:read"}, "organiser", 200),
    Route("POST", "/events/{event}/bookings", {"bookings:write"}, "buyer", 201, {"labels": ["A1"]}),
    Route("GET", "/me/bookings", {"bookings:read"}, "buyer", 200),
    Route("GET", "/users/me", set(), "buyer", 200),
]
PUBLIC = [
    ("GET", "/venues"),
    ("GET", "/events"),
    ("GET", "/events/{event}"),
]
AUTH_ROUTES = {
    ("POST", "/auth/signup"),
    ("POST", "/auth/token"),
    ("POST", "/auth/refresh"),
    ("POST", "/auth/logout"),
    ("GET", "/auth/oidc/start"),
    ("GET", "/auth/oidc/callback"),
}
IDS = [f"{r.method} {r.path}" for r in PROTECTED]


@pytest.fixture
async def world(client, db_url) -> dict[str, int]:
    users = {
        "organiser": await signup(client, "olu@example.com", "organiser"),
        "buyer": await signup(client, "bea@example.com", "buyer"),
    }
    [venue] = await fetch(
        db_url,
        "INSERT INTO venues (name, city, capacity) VALUES ('Blue Hall', 'Pune', 50) RETURNING id",
    )
    [event] = await fetch(
        db_url,
        "INSERT INTO events (venue_id, organiser_id, title, starts_at) "
        "VALUES ($1, $2, 'Rock Night', '2027-03-01 19:30+00') RETURNING id",
        venue["id"],
        users["organiser"],
    )
    await fetch(
        db_url,
        "INSERT INTO seats (event_id, label, price_cents) "
        "VALUES ($1, 'A1', 1500), ($1, 'A2', 1500)",
        event["id"],
    )
    return {**users, "venue": venue["id"], "event": event["id"]}


async def call(client, route: Route, world: dict[str, int], token: str | None):
    path = route.path.replace("{event}", str(world["event"]))
    body = route.body
    if body and "venue_id" in body:
        body = {**body, "venue_id": world["venue"]}
    headers = bearer(token) if token is not None else {}
    return await client.request(route.method, path, json=body, headers=headers)


@pytest.mark.parametrize("route", PROTECTED, ids=IDS)
async def test_no_token_is_401(client, world, route: Route) -> None:
    r = await call(client, route, world, None)
    assert r.status_code == 401, f"{route.method} {route.path} without a token: {r.status_code}"
    challenge_params(r.headers.get("www-authenticate", ""))


@pytest.mark.parametrize("route", PROTECTED, ids=IDS)
async def test_the_needed_scopes_are_enough(client, api, world, route: Route) -> None:
    r = await call(client, route, world, token_for(api, world[route.role], route.needs))
    assert r.status_code == route.ok, f"{route.method} {route.path}: {r.status_code} {r.text}"


@pytest.mark.parametrize("route", [r for r in PROTECTED if r.needs], ids=lambda r: r.path)
async def test_a_missing_scope_is_403_with_a_challenge(client, api, world, route: Route) -> None:
    # Every needed scope on its own: a route that needs two scopes needs both, not either.
    for missing in sorted(route.needs):
        scopes = ROLE_SCOPES[route.role] - {missing}
        r = await call(client, route, world, token_for(api, world[route.role], scopes))
        where = f"{route.method} {route.path} without {missing}"
        assert r.status_code == 403 and error_code(r) == "insufficient_scope", (
            f"{where}: {r.status_code} {r.text}"
        )
        params = challenge_params(r.headers.get("www-authenticate", ""))
        assert params.get("error") == "insufficient_scope", params
        assert set(params.get("scope", "").split()) == route.needs, params


@pytest.mark.parametrize("route", [r for r in PROTECTED if r.needs], ids=lambda r: r.path)
async def test_the_other_role_is_403_whatever_its_token_claims(
    client, api, world, route: Route
) -> None:
    other = "buyer" if route.role == "organiser" else "organiser"
    everything = ROLE_SCOPES["buyer"] | ROLE_SCOPES["organiser"]
    r = await call(client, route, world, token_for(api, world[other], everything))
    assert r.status_code == 403, f"a {other} called {route.method} {route.path}: {r.status_code}"


async def test_login_grants_at_most_the_role_scopes(client, world) -> None:
    async def granted(email: str, scope: str | None) -> tuple[int, str]:
        data = {"username": email, "password": PASSWORD}
        if scope is not None:
            data["scope"] = scope
        r = await client.post("/auth/token", data=data)
        return r.status_code, r.json().get("scope", r.json().get("error", {}).get("code"))

    assert await granted("bea@example.com", None) == (200, "bookings:read bookings:write")
    assert await granted("olu@example.com", "events:write") == (200, "events:write")
    assert await granted("bea@example.com", "events:write bookings:read admin") == (
        200,
        "bookings:read",
    ), "a buyer must not get organiser scopes"
    assert await granted("bea@example.com", "venues:write") == (400, "invalid_scope")


@pytest.mark.parametrize(("method", "path"), PUBLIC)
async def test_reading_the_catalogue_needs_no_token(client, world, method: str, path: str) -> None:
    r = await client.request(method, path.replace("{event}", str(world["event"])))
    assert r.status_code == 200, r.text


async def test_a_buyer_books_and_sees_the_booking(client, api, world) -> None:
    buyer = token_for(api, world["buyer"], ROLE_SCOPES["buyer"])
    r = await client.post(
        f"/events/{world['event']}/bookings", json={"labels": ["A2"]}, headers=bearer(buyer)
    )
    assert r.status_code == 201, r.text
    r = await client.get("/me/bookings", headers=bearer(buyer))
    assert r.json() == [{"event_id": world["event"], "label": "A2"}], r.text
    organiser = token_for(api, world["organiser"], ROLE_SCOPES["organiser"])
    r = await client.post(
        "/events",
        json={**PROTECTED[1].body, "venue_id": world["venue"]},  # type: ignore[dict-item]
        headers=bearer(organiser),
    )
    assert r.status_code == 201 and r.json()["organiser_id"] == world["organiser"], r.text
    r = await client.get(f"/events/{world['event']}/sales", headers=bearer(organiser))
    assert r.json() == {"event_id": world["event"], "seats_sold": 1, "revenue_cents": 1500}, r.text


async def test_sales_are_for_the_events_own_organiser(client, api, world) -> None:
    other = await signup(client, "ola@example.com", "organiser")
    token = token_for(api, other, ROLE_SCOPES["organiser"])
    r = await client.get(f"/events/{world['event']}/sales", headers=bearer(token))
    assert r.status_code == 403 and error_code(r) == "not_owner", r.text


async def test_the_tables_cover_every_route(api) -> None:
    routes = {
        (method.upper(), path) for path, item in api.openapi()["paths"].items() for method in item
    }
    listed = (
        {(r.method, r.path.replace("{event}", "{event_id}")) for r in PROTECTED}
        | {(m, p.replace("{event}", "{event_id}")) for m, p in PUBLIC}
        | AUTH_ROUTES
    )
    assert routes == listed, f"routes the tests don't know: {routes - listed}"
