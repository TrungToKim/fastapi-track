"""Milestone 2: seats in bulk (sections x rows x numbers), all or nothing, and the seat map."""

from conftest import SECTIONS, all_seats, assert_problem, buyer, fetch, make_event, organiser


async def _seat_count(db_url: str) -> int:
    return (await fetch(db_url, "SELECT count(*) AS n FROM seats"))[0]["n"]


async def test_seats_are_created_per_section_row_and_number(client, db_url: str) -> None:
    olu = await organiser(db_url)
    event = await make_event(client, olu)
    r = await client.post(f"/events/{event['id']}/seats", json={"sections": SECTIONS}, headers=olu)
    assert r.status_code == 201, r.text
    items = r.json()["items"]
    got = {(s["section"], s["row"], s["number"], s["priceCents"]) for s in items}
    expected = {("Stalls", row, n, 4500) for row in "AB" for n in (1, 2, 3)} | {
        ("Balcony", "C", n, 2500) for n in (1, 2)
    }
    assert got == expected and len(items) == 8, items
    assert all(isinstance(s["id"], str) and s["status"] == "available" for s in items), items
    rows = await fetch(
        db_url,
        'SELECT section, "row", number, price_cents FROM seats ORDER BY section, "row", number',
    )
    assert {(r["section"], r["row"], r["number"], r["price_cents"]) for r in rows} == expected


async def test_adding_seats_is_all_or_nothing(client, db_url: str) -> None:
    olu = await organiser(db_url)
    event = await make_event(client, olu, sections=SECTIONS)
    url = f"/events/{event['id']}/seats"
    again = [
        {"name": "Box", "rows": ["K"], "seatsPerRow": 4, "priceCents": 9000},
        {"name": "Stalls", "rows": ["B", "Z"], "seatsPerRow": 3, "priceCents": 4500},  # B exists
    ]
    assert_problem(await client.post(url, json={"sections": again}, headers=olu), 409)
    assert await _seat_count(db_url) == 8, (
        "a request with one existing seat must save none of its seats"
    )
    same_twice = [
        {"name": "Box", "rows": ["K"], "seatsPerRow": 2, "priceCents": 9000},
        {"name": "Box", "rows": ["K"], "seatsPerRow": 2, "priceCents": 8000},
    ]
    assert_problem(await client.post(url, json={"sections": same_twice}, headers=olu), 409)
    assert await _seat_count(db_url) == 8


async def test_seat_input_is_validated(client, db_url: str) -> None:
    olu = await organiser(db_url)
    event = await make_event(client, olu)
    url = f"/events/{event['id']}/seats"
    bad = [
        {"name": "Stalls", "rows": ["A"], "seatsPerRow": 3, "priceCents": 45.5},
        {"name": "Stalls", "rows": ["A"], "seatsPerRow": 3, "priceCents": -1},
        {"name": "Stalls", "rows": [], "seatsPerRow": 3, "priceCents": 100},
        {"name": "Stalls", "rows": ["A"], "seatsPerRow": 0, "priceCents": 100},
        {
            "name": "Huge",
            "rows": [f"R{i}" for i in range(100)],
            "seatsPerRow": 200,
            "priceCents": 1,
        },
    ]
    for section in bad:
        assert_problem(await client.post(url, json={"sections": [section]}, headers=olu), 400)
    assert await _seat_count(db_url) == 0


async def test_only_the_organiser_of_a_draft_adds_seats(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    kim = await organiser(db_url, "kim@example.com")
    event = await make_event(client, olu)
    url = f"/events/{event['id']}/seats"
    assert_problem(await client.post(url, json={"sections": SECTIONS}, headers=kim), 404)
    assert_problem(
        await client.post(url, json={"sections": SECTIONS}, headers=await buyer(db_url)), 403
    )
    assert_problem(await client.post(url, json={"sections": SECTIONS}), 401)
    await client.post(f"/events/{event['id']}/publish", headers=olu)
    assert_problem(await client.post(url, json={"sections": SECTIONS}, headers=olu), 409)
    assert await _seat_count(db_url) == 0


async def test_the_seat_map_follows_the_event_visibility(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    kim = await organiser(db_url, "kim@example.com")
    event = await make_event(client, olu, sections=SECTIONS)
    url = f"/events/{event['id']}/seats"
    assert len(await all_seats(client, event["id"], olu)) == 8
    for headers in [{}, kim]:
        assert_problem(await client.get(url, headers=headers), 404)
    await client.post(f"/events/{event['id']}/publish", headers=olu)
    seats = await all_seats(client, event["id"])
    assert len(seats) == 8
    for seat in seats:
        assert set(seat) == {"id", "section", "row", "number", "priceCents", "status"}, seat
        assert seat["status"] == "available"


async def test_the_seat_map_is_paginated_without_gaps(client, db_url: str) -> None:
    olu = await organiser(db_url)
    sections = [{"name": "Stalls", "rows": ["A", "B", "C"], "seatsPerRow": 4, "priceCents": 100}]
    event = await make_event(client, olu, sections=sections, publish=True)
    seen: list[str] = []
    cursor = None
    for _ in range(10):
        params = {"limit": 5, **({"cursor": cursor} if cursor else {})}
        r = await client.get(f"/events/{event['id']}/seats", params=params)
        assert r.status_code == 200, r.text
        page = r.json()
        assert len(page["items"]) <= 5
        seen += [s["id"] for s in page["items"]]
        cursor = page["nextCursor"]
        if cursor is None:
            break
    assert len(seen) == 12 and len(set(seen)) == 12, f"pages must cover every seat once: {seen}"
