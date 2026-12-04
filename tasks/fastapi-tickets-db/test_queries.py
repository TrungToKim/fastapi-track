"""Eager loading: no lazy loads in async code, and no N+1 queries."""

from conftest import QueryCounter, app_engine, make_event, make_venue
from httpx import AsyncClient
from sqlalchemy import inspect


async def _seed(client: AsyncClient, venue_id: int, count: int, start: int = 0) -> None:
    for i in range(start, start + count):
        labels = tuple(f"R{i}S{n}" for n in range(1, 4))
        await make_event(
            client, venue_id, labels, title=f"Show {i}", starts_at=f"2027-04-{i + 1:02d}T20:00:00Z"
        )


async def test_list_events_returns_venue_and_seats(client: AsyncClient) -> None:
    venue_id = await make_venue(client)
    later = await make_event(
        client, venue_id, ("B1", "B2"), title="Later", starts_at="2027-06-01T20:00:00Z"
    )
    early = await make_event(
        client, venue_id, ("A1",), title="Early", starts_at="2027-05-01T20:00:00Z"
    )
    r = await client.get("/events")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [e["id"] for e in body] == [early, later], "Order events by starts_at"
    assert body[1]["venue"] == {"id": venue_id, "name": "Blue Hall", "city": "Pune"}
    assert [s["label"] for s in body[1]["seats"]] == ["B1", "B2"], "Seats in id order"
    assert body[1]["seats_available"] == 2


async def test_list_events_uses_a_fixed_number_of_queries(api, client: AsyncClient) -> None:
    venue_id = await make_venue(client)
    await _seed(client, venue_id, 2)
    await client.get("/events")  # warm-up: the first connection runs setup queries of its own
    with QueryCounter(app_engine(api)) as small:
        r = await client.get("/events")
    assert r.status_code == 200 and len(r.json()) == 2, r.text
    await _seed(client, venue_id, 6, start=2)
    with QueryCounter(app_engine(api)) as big:
        r = await client.get("/events")
    assert r.status_code == 200 and len(r.json()) == 8, r.text
    assert big.count == small.count, (
        f"GET /events ran {small.count} queries for 2 events but {big.count} for 8: that is the "
        "N+1 "
        "problem. Load venue and seats for all events at once.\nQueries for 8 "
        f"events:\n{big.report()}"
    )
    assert small.count <= 3, f"Expected at most 3 queries, got {small.count}:\n{small.report()}"


async def test_get_event_uses_at_most_three_queries(api, client: AsyncClient) -> None:
    venue_id = await make_venue(client)
    event_id = await make_event(client, venue_id, tuple(f"A{n}" for n in range(1, 21)))
    await client.get("/events")
    with QueryCounter(app_engine(api)) as counter:
        r = await client.get(f"/events/{event_id}")
    assert r.status_code == 200 and len(r.json()["seats"]) == 20, r.text
    assert counter.count <= 3, (
        f"Expected at most 3 queries, got {counter.count}:\n{counter.report()}"
    )


async def test_services_return_events_with_venue_and_seats_loaded(api, client: AsyncClient) -> None:
    from app.services.events import get_event, list_events

    venue_id = await make_venue(client)
    event_id = await make_event(client, venue_id)
    async with api.state.sessionmaker() as session:
        events = list(await list_events(session))
        one = await get_event(session, event_id)
    # The session is closed now: anything not loaded can't be loaded any more.
    for event in [*events, one]:
        unloaded = inspect(event).unloaded & {"venue", "seats"}
        assert not unloaded, (
            f"{sorted(unloaded)} not loaded. Load them in the query with selectinload() or "
            "joinedload(): "
            "in async code a lazy load raises MissingGreenlet."
        )
        assert event.venue.name == "Blue Hall"
        assert [s.label for s in event.seats] == ["A1", "A2", "A3"]


async def test_create_event_returns_venue_and_seats(client: AsyncClient) -> None:
    venue_id = await make_venue(client)
    body = {
        "title": "Jazz",
        "venue_id": venue_id,
        "starts_at": "2027-01-10T18:00:00Z",
        "seats": [{"label": "A1", "price_cents": 2500}, {"label": "A2", "price_cents": 0}],
    }
    r = await client.post("/events", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["venue"]["name"] == "Blue Hall" and out["seats_available"] == 2, out
    assert out["seats"] == [
        {"label": "A1", "price_cents": 2500, "booked": False},
        {"label": "A2", "price_cents": 0, "booked": False},
    ]


async def test_booking_uses_the_same_queries_for_one_seat_or_many(api, client: AsyncClient) -> None:
    venue_id = await make_venue(client)
    one = await make_event(client, venue_id, ("A1",))
    many = await make_event(client, venue_id, tuple(f"B{n}" for n in range(1, 11)))
    await client.get("/events")
    with QueryCounter(app_engine(api)) as single:
        r = await client.post(
            f"/events/{one}/bookings", json={"labels": ["A1"], "customer": "asha"}
        )
    assert r.status_code == 201, r.text
    labels = [f"B{n}" for n in range(1, 11)]
    with QueryCounter(app_engine(api)) as ten:
        r = await client.post(
            f"/events/{many}/bookings", json={"labels": labels, "customer": "ravi"}
        )
    assert r.status_code == 201, r.text
    assert ten.count == single.count, (
        f"Booking 1 seat ran {single.count} queries, booking 10 ran {ten.count}. Load the seats "
        "with one "
        f"query (WHERE label IN ...), not one per label.\nQueries for 10 seats:\n{ten.report()}"
    )
