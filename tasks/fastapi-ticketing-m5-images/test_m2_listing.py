"""Milestone 2: the public event list. Published and upcoming only, keyset pagination by
(startsAt, id) that stays stable while events are added and removed, and no N+1 queries."""

from typing import Any

from conftest import (
    QueryCounter,
    app_engine,
    assert_problem,
    days_ahead,
    fetch,
    make_event,
    make_venue,
    organiser,
)


async def _page(client, limit: int, cursor: str | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"limit": limit}
    if cursor is not None:
        params["cursor"] = cursor
    r = await client.get("/events", params=params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"items", "nextCursor"}, f"a list is {{items, nextCursor}}: {sorted(body)}"
    return body


async def _walk(client, limit: int) -> list[str]:
    ids: list[str] = []
    cursor = None
    for _ in range(50):
        page = await _page(client, limit, cursor)
        ids += [e["id"] for e in page["items"]]
        cursor = page["nextCursor"]
        if cursor is None:
            return ids
    raise AssertionError("nextCursor never became null")


async def test_only_published_upcoming_events_are_listed(client, db_url: str) -> None:
    olu = await organiser(db_url)
    venue = await make_venue(client, olu)
    later = await make_event(client, olu, venue["id"], starts_at=days_ahead(20), publish=True)
    sooner = await make_event(client, olu, venue["id"], starts_at=days_ahead(10), publish=True)
    await make_event(client, olu, venue["id"], starts_at=days_ahead(5))  # a draft
    cancelled = await make_event(client, olu, venue["id"], starts_at=days_ahead(6), publish=True)
    await client.post(f"/events/{cancelled['id']}/cancel", headers=olu)
    over = await make_event(client, olu, venue["id"], starts_at=days_ahead(7), publish=True)
    await fetch(
        db_url,
        "UPDATE events SET starts_at = now() - interval '1 hour' WHERE id::text = $1",
        over["id"],
    )
    page = await _page(client, 20)
    assert [e["id"] for e in page["items"]] == [sooner["id"], later["id"]], page
    assert page["nextCursor"] is None
    assert page["items"][0]["venue"] == {"id": venue["id"], "name": "Blue Hall", "city": "Pune"}


async def test_pages_follow_starts_at_then_id_without_gaps_or_repeats(client, db_url: str) -> None:
    olu = await organiser(db_url)
    venue = await make_venue(client, olu)
    same_time = days_ahead(12)
    made = [
        await make_event(client, olu, venue["id"], starts_at=same_time, publish=True)
        for _ in range(5)
    ]
    made += [await make_event(client, olu, venue["id"], starts_at=days_ahead(3), publish=True)]
    expected = [made[5]["id"], *sorted(e["id"] for e in made[:5])]
    for limit in (1, 2, 4):
        assert await _walk(client, limit) == expected, (
            f"limit={limit}: events with the same startsAt must still come once each, ordered by id"
        )


async def test_keyset_pages_are_stable_when_events_are_added_or_removed(
    client, db_url: str
) -> None:
    olu = await organiser(db_url)
    venue = await make_venue(client, olu)
    events = [
        await make_event(client, olu, venue["id"], starts_at=days_ahead(10 + i), publish=True)
        for i in range(6)
    ]
    ids = [e["id"] for e in events]
    first = await _page(client, 2)
    assert [e["id"] for e in first["items"]] == ids[:2]
    # A new event that sorts before the cursor: with OFFSET the next page would repeat one.
    await make_event(client, olu, venue["id"], starts_at=days_ahead(1), publish=True)
    second = await _page(client, 2, first["nextCursor"])
    assert [e["id"] for e in second["items"]] == ids[2:4], (
        "an event added before the cursor must not shift the next page: it starts right after "
        "the cursor's (startsAt, id)"
    )
    # Two events of the earlier pages cancelled: with OFFSET the next page would skip two.
    for event_id in ids[:2]:
        await client.post(f"/events/{event_id}/cancel", headers=olu)
    third = await _page(client, 2, second["nextCursor"])
    assert [e["id"] for e in third["items"]] == ids[4:6], (
        "events removed before the cursor must not shift the next page"
    )
    assert third["nextCursor"] is None, "no cursor after the last page"


async def test_bad_list_parameters_are_400(client) -> None:
    assert_problem(await client.get("/events", params={"cursor": "not-a-cursor!"}), 400)
    assert_problem(await client.get("/events", params={"limit": 0}), 400)
    assert_problem(await client.get("/events", params={"limit": 101}), 400)


async def test_the_list_runs_a_fixed_number_of_queries(api, client, db_url: str) -> None:
    olu = await organiser(db_url)

    async def seed(count: int) -> None:
        for i in range(count):
            venue = await make_venue(client, olu, name=f"Hall {i}")  # a venue per event
            await make_event(client, olu, venue["id"], publish=True)

    await seed(2)
    await client.get("/events")  # warm-up: a new connection runs setup queries of its own
    with QueryCounter(app_engine(api)) as small:
        r = await client.get("/events")
    assert r.status_code == 200 and len(r.json()["items"]) == 2, r.text
    await seed(6)
    with QueryCounter(app_engine(api)) as big:
        r = await client.get("/events")
    assert r.status_code == 200 and len(r.json()["items"]) == 8, r.text
    assert len(small.queries) >= 1, (
        "no query reached app.state.engine: the app must use the engine the lifespan made"
    )
    assert len(big.queries) == len(small.queries), (
        f"GET /events ran {len(small.queries)} queries for 2 events but {len(big.queries)} for 8: "
        "the N+1 problem. Load the venues in the same query (a JOIN) or in one more.\n"
        f"Queries for 8 events:\n{big.report()}"
    )
    assert len(small.queries) <= 3, f"at most 3 queries, got:\n{small.report()}"
