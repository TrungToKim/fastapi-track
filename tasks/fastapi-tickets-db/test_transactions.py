"""Transactions: all or nothing, and the database decides races."""

import asyncio

from conftest import VENUE, error_code, fetch, make_event, make_venue, seats
from httpx import ASGITransport, AsyncClient


async def _count(db_url: str, table: str) -> int:
    return (await fetch(db_url, f"SELECT count(*) AS n FROM {table}"))[0]["n"]


async def _booked(db_url: str, event_id: int) -> dict[str, str | None]:
    rows = await fetch(db_url, "SELECT label, booked_by FROM seats WHERE event_id = $1", event_id)
    return {row["label"]: row["booked_by"] for row in rows}


def _event_body(venue_id: int, *labels: str) -> dict:
    return {
        "title": "Rock Night",
        "venue_id": venue_id,
        "starts_at": "2027-03-01T19:30:00Z",
        "seats": seats(*labels),
    }


async def test_duplicate_seat_labels_save_nothing(client: AsyncClient, db_url: str) -> None:
    venue_id = await make_venue(client)
    r = await client.post("/events", json=_event_body(venue_id, "A1", "A2", "A1"))
    assert r.status_code == 409 and error_code(r) == "duplicate_seat", r.text
    assert await _count(db_url, "events") == 0, (
        "The event was saved without its seats: save the event and its seats in one transaction"
    )
    assert await _count(db_url, "seats") == 0


async def test_too_many_seats_save_nothing(client: AsyncClient, db_url: str) -> None:
    venue_id = await make_venue(client, capacity=2)
    r = await client.post("/events", json=_event_body(venue_id, "A1", "A2", "A3"))
    assert r.status_code == 409 and error_code(r) == "capacity_exceeded", r.text
    assert await _count(db_url, "events") == 0 and await _count(db_url, "seats") == 0


async def test_unknown_venue_is_404(client: AsyncClient, db_url: str) -> None:
    r = await client.post("/events", json=_event_body(999, "A1"))
    assert r.status_code == 404, r.text
    assert r.json()["error"]["message"] == "Venue 999 not found"
    assert await _count(db_url, "events") == 0


async def test_unknown_event_is_404(client: AsyncClient) -> None:
    r = await client.get("/events/999")
    assert r.status_code == 404 and r.json()["error"]["message"] == "Event 999 not found", r.text
    r = await client.post("/events/999/bookings", json={"labels": ["A1"], "customer": "asha"})
    assert r.status_code == 404 and r.json()["error"]["message"] == "Event 999 not found", r.text


async def test_booking_marks_the_seats(client: AsyncClient, db_url: str) -> None:
    venue_id = await make_venue(client)
    event_id = await make_event(client, venue_id)
    r = await client.post(
        f"/events/{event_id}/bookings", json={"labels": ["A3", "A1"], "customer": "asha"}
    )
    assert r.status_code == 201, r.text
    assert r.json() == {"event_id": event_id, "customer": "asha", "labels": ["A1", "A3"]}
    assert await _booked(db_url, event_id) == {"A1": "asha", "A2": None, "A3": "asha"}
    event = (await client.get(f"/events/{event_id}")).json()
    assert event["seats_available"] == 1


async def test_booking_with_an_unknown_seat_books_nothing(client: AsyncClient, db_url: str) -> None:
    venue_id = await make_venue(client)
    event_id = await make_event(client, venue_id)
    r = await client.post(
        f"/events/{event_id}/bookings", json={"labels": ["A1", "Z9"], "customer": "asha"}
    )
    assert r.status_code == 404 and r.json()["error"]["message"] == "Seat Z9 not found", r.text
    assert await _booked(db_url, event_id) == {"A1": None, "A2": None, "A3": None}, (
        "A failed booking must leave every seat free: roll the transaction back"
    )


async def test_booking_with_a_taken_seat_books_nothing(client: AsyncClient, db_url: str) -> None:
    venue_id = await make_venue(client)
    event_id = await make_event(client, venue_id)
    r = await client.post(
        f"/events/{event_id}/bookings", json={"labels": ["A2"], "customer": "ravi"}
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        f"/events/{event_id}/bookings", json={"labels": ["A1", "A2"], "customer": "asha"}
    )
    assert r.status_code == 409 and error_code(r) == "seat_taken", r.text
    assert await _booked(db_url, event_id) == {"A1": None, "A2": "ravi", "A3": None}, (
        "A failed booking must leave every seat as it was: roll the transaction back"
    )


async def test_one_seat_booked_at_the_same_moment_has_one_winner(
    client: AsyncClient, db_url: str
) -> None:
    venue_id = await make_venue(client)
    for _ in range(3):
        event_id = await make_event(client, venue_id)
        customers = [f"fan{i}" for i in range(10)]
        results = await asyncio.gather(
            *(
                client.post(f"/events/{event_id}/bookings", json={"labels": ["A1"], "customer": c})
                for c in customers
            )
        )
        codes = sorted(r.status_code for r in results)
        assert codes == [201] + [409] * 9, (
            "10 people booked seat A1 at the same moment: expected one 201 and nine 409, got "
            f"{codes}. "
            "Lock the rows (SELECT ... FOR UPDATE) or update only free seats."
        )
        winner = next(r.json()["customer"] for r in results if r.status_code == 201)
        assert (await _booked(db_url, event_id))["A1"] == winner


async def test_overlapping_bookings_never_half_succeed(client: AsyncClient, db_url: str) -> None:
    venue_id = await make_venue(client)
    for _ in range(3):
        event_id = await make_event(client, venue_id, ("A1", "A2", "A3"))
        url = f"/events/{event_id}/bookings"
        first, second = await asyncio.gather(
            client.post(url, json={"labels": ["A1", "A2"], "customer": "asha"}),
            client.post(url, json={"labels": ["A2", "A3"], "customer": "ravi"}),
        )
        assert sorted([first.status_code, second.status_code]) == [201, 409], (
            first.text,
            second.text,
        )
        booked = await _booked(db_url, event_id)
        if first.status_code == 201:
            assert booked == {"A1": "asha", "A2": "asha", "A3": None}, booked
        else:
            assert booked == {"A1": None, "A2": "ravi", "A3": "ravi"}, booked


async def test_same_venue_name_at_the_same_moment_is_409_not_500(api, db_url: str) -> None:
    transport = ASGITransport(app=api, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        results = await asyncio.gather(*(c.post("/venues", json=VENUE) for _ in range(6)))
    codes = sorted(r.status_code for r in results)
    assert codes == [201] + [409] * 5, (
        "6 requests created 'Blue Hall' at the same moment: expected one 201 and five 409, got "
        f"{codes}. "
        "A SELECT before the INSERT can't see the other requests: let the UNIQUE constraint decide "
        "and turn "
        "its IntegrityError into a 409."
    )
    assert await _count(db_url, "venues") == 1
