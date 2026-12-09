"""TODO 2 and 3: every route checks every scope it needs, on every request."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from conftest import bearer, challenge_params, error_code, fetch, signup, token_for

ROLE_SCOPES = {
    "buyer": {"events:read", "bookings:read", "bookings:write"},
    "organiser": {"events:read", "events:write", "reports:read"},
}


@dataclass
class Route:
    method: str
    path: str  # {event} is the organiser's event
    needs: set[str]
    role: str  # a role that may call it
    ok: int
    body: dict[str, Any] | None = field(default=None)


ROUTES = [
    Route("GET", "/events", {"events:read"}, "buyer", 200),
    Route("GET", "/events/{event}", {"events:read"}, "buyer", 200),
    Route(
        "POST",
        "/events",
        {"events:write"},
        "organiser",
        201,
        {"title": "Jazz", "starts_at": "2027-05-01T20:00:00+00:00", "seats_total": 80},
    ),
    Route("DELETE", "/events/{event}", {"events:write"}, "organiser", 204),
    Route("GET", "/events/{event}/sales", {"events:read", "reports:read"}, "organiser", 200),
    Route("POST", "/events/{event}/bookings", {"bookings:write"}, "buyer", 201, {"quantity": 2}),
    Route("GET", "/me/bookings", {"bookings:read"}, "buyer", 200),
    Route("GET", "/users/me", set(), "buyer", 200),
]
PUBLIC = {("POST", "/auth/signup"), ("POST", "/auth/token")}
IDS = [f"{r.method} {r.path}" for r in ROUTES]


@pytest.fixture
async def world(client, db_url) -> dict[str, int]:
    users = {
        "organiser": await signup(client, "olu@example.com", "organiser"),
        "buyer": await signup(client, "bea@example.com", "buyer"),
    }
    [row] = await fetch(
        db_url,
        "INSERT INTO events (organiser_id, title, starts_at, seats_total) "
        "VALUES ($1, 'Rock Night', '2027-03-01 19:30+00', 100) RETURNING id",
        users["organiser"],
    )
    return {**users, "event": row["id"]}


async def call(client, route: Route, world: dict[str, int], token: str | None):
    path = route.path.replace("{event}", str(world["event"]))
    headers = bearer(token) if token is not None else {}
    return await client.request(route.method, path, json=route.body, headers=headers)


@pytest.mark.parametrize("route", ROUTES, ids=IDS)
async def test_no_token_is_401(client, world, route: Route) -> None:
    r = await call(client, route, world, None)
    assert r.status_code == 401, f"{route.method} {route.path} without a token: {r.status_code}"
    challenge_params(r.headers.get("www-authenticate", ""))


@pytest.mark.parametrize("route", ROUTES, ids=IDS)
async def test_a_bad_token_is_401_not_403(client, world, route: Route) -> None:
    r = await call(client, route, world, "not.a.jwt")
    assert r.status_code == 401, f"{route.method} {route.path}, bad token: {r.status_code}"


@pytest.mark.parametrize("route", ROUTES, ids=IDS)
async def test_exactly_the_needed_scopes_are_enough(client, api, world, route: Route) -> None:
    token = token_for(api, world[route.role], route.needs)
    r = await call(client, route, world, token)
    assert r.status_code == route.ok, (
        f"{route.method} {route.path} with the scopes {sorted(route.needs)}: "
        f"{r.status_code} {r.text}"
    )


@pytest.mark.parametrize(
    "route", [r for r in ROUTES if r.needs], ids=lambda r: f"{r.method} {r.path}"
)
async def test_each_missing_scope_is_403_with_a_challenge(client, api, world, route: Route) -> None:
    for missing in sorted(route.needs):
        scopes = ROLE_SCOPES[route.role] - {missing}
        r = await call(client, route, world, token_for(api, world[route.role], scopes))
        where = f"{route.method} {route.path} without {missing}"
        assert r.status_code == 403, f"{where}: {r.status_code} {r.text}"
        assert error_code(r) == "insufficient_scope", f"{where}: {r.text}"
        params = challenge_params(r.headers.get("www-authenticate", ""))
        assert params.get("error") == "insufficient_scope", f"{where}: {params}"
        assert set(params.get("scope", "").split()) == route.needs, (
            f"{where}: the challenge must list the scopes this route needs, "
            f"{sorted(route.needs)}; got scope={params.get('scope')!r}"
        )


def other_role(route: Route) -> str:
    return "buyer" if route.role == "organiser" else "organiser"


ONE_ROLE_ROUTES = [r for r in ROUTES if not r.needs <= ROLE_SCOPES[other_role(r)]]


@pytest.mark.parametrize("route", ONE_ROLE_ROUTES, ids=lambda r: f"{r.method} {r.path}")
async def test_a_token_cannot_go_beyond_the_role(client, api, world, route: Route) -> None:
    other = other_role(route)
    everything = ROLE_SCOPES["buyer"] | ROLE_SCOPES["organiser"]
    r = await call(client, route, world, token_for(api, world[other], everything))
    assert r.status_code == 403, (
        f"a {other} token that claims every scope called {route.method} {route.path}: "
        f"{r.status_code}. Only the scopes the user's role allows count."
    )


async def test_the_table_covers_every_route(api) -> None:
    routes = {
        (method.upper(), path) for path, item in api.openapi()["paths"].items() for method in item
    }
    listed = {(r.method, r.path.replace("{event}", "{event_id}")) for r in ROUTES} | PUBLIC
    assert routes == listed, f"routes not in this test's table: {routes - listed}"
