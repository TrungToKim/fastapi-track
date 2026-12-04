"""Milestone 3: roles on every organiser route, and another organiser's rows are 404 (no IDOR)."""

from typing import Any

from conftest import SECTIONS, assert_problem, browser, days_ahead, fetch, make_event, member


def _organiser_routes(event_id: str, venue_id: str) -> list[tuple[str, str, Any]]:
    return [
        ("POST", "/venues", {"name": "Hall", "city": "Pune"}),
        ("POST", "/events", {"venueId": venue_id, "title": "Gig", "startsAt": days_ahead(9)}),
        ("PATCH", f"/events/{event_id}", {"title": "Changed"}),
        ("POST", f"/events/{event_id}/seats", {"sections": SECTIONS}),
        ("POST", f"/events/{event_id}/publish", None),
        ("POST", f"/events/{event_id}/cancel", None),
    ]


async def _snapshot(db_url: str) -> list[Any]:
    rows = await fetch(
        db_url,
        "SELECT (SELECT count(*) FROM venues) AS v, (SELECT count(*) FROM events) AS e, "
        "(SELECT count(*) FROM seats) AS s, "
        "(SELECT string_agg(title || ':' || status, ',' ORDER BY title) FROM events) AS t",
    )
    return list(rows[0].values())


async def test_buyers_and_strangers_are_kept_off_every_organiser_route(api, db_url: str) -> None:
    olu = await member(api, "olu@example.com", "organiser")
    bea = await member(api, "bea@example.com", "buyer")
    async with browser(api) as c:
        event = await make_event(c, olu)
        before = await _snapshot(db_url)
        for method, url, body in _organiser_routes(event["id"], event["venue"]["id"]):
            r = await c.request(method, url, json=body, headers=bea)
            assert_problem(r, 403)
            r = await c.request(method, url, json=body)
            assert_problem(r, 401)
        assert await _snapshot(db_url) == before, "a refused request must change nothing"


async def test_another_organisers_rows_are_not_found(api, db_url: str) -> None:
    olu = await member(api, "olu@example.com", "organiser")
    kim = await member(api, "kim@example.com", "organiser")
    async with browser(api) as c:
        event = await make_event(c, olu, sections=SECTIONS)
        before = await _snapshot(db_url)
        for method, url, body in _organiser_routes(event["id"], event["venue"]["id"])[1:]:
            r = await c.request(method, url, json=body, headers=kim)
            assert_problem(r, 404)
        assert_problem(await c.get(f"/events/{event['id']}", headers=kim), 404)
        assert_problem(await c.get(f"/events/{event['id']}/seats", headers=kim), 404)
        assert await _snapshot(db_url) == before, "a refused request must change nothing"
        # The real owner still can.
        r = await c.post(f"/events/{event['id']}/publish", headers=olu)
        assert r.status_code == 200, r.text


async def test_me_shows_who_is_calling(api) -> None:
    bea = await member(api, "bea@example.com", "buyer")
    async with browser(api) as c:
        r = await c.get("/me", headers=bea)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["email"] == "bea@example.com" and body["role"] == "buyer", body
    assert body["emailVerified"] is False and isinstance(body["id"], str), body
    assert "passwordHash" not in body and "password_hash" not in body, body
