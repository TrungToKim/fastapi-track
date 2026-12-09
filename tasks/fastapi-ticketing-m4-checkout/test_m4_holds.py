"""Milestone 4: holds. All or nothing, private, and freed lazily when they expire."""

from datetime import UTC, datetime, timedelta

from conftest import (
    PROBLEM_BASE,
    assert_problem,
    buyer,
    count,
    event_on_sale,
    expire_hold,
    fetch,
    hold,
    make_event,
    organiser,
    statuses,
)


async def test_a_hold_reserves_the_seats_for_ten_minutes(client, db_url: str) -> None:
    event, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    wanted = [seats[0]["id"], seats[1]["id"]]
    r = await hold(client, ana, event["id"], wanted)
    assert r.status_code == 201, r.text
    body = r.json()
    assert {"id", "seatIds", "expiresAt"} <= set(body), body
    assert sorted(body["seatIds"]) == sorted(wanted) and isinstance(body["id"], str), body
    expires = datetime.fromisoformat(body["expiresAt"].replace("Z", "+00:00"))
    expected = datetime.now(UTC) + timedelta(minutes=10)
    assert abs((expires - expected).total_seconds()) < 60, f"expiresAt is now + 10 minutes: {body}"
    seen = await statuses(client, event["id"])
    assert [seen[s] for s in wanted] == ["held", "held"]
    assert sum(1 for v in seen.values() if v == "available") == len(seats) - 2
    seat_map = (await client.get(f"/events/{event['id']}/seats", headers=ana)).json()["items"]
    assert all(
        set(s) == {"id", "section", "row", "number", "priceCents", "status"} for s in seat_map
    ), "nobody sees who holds a seat, not even with a token"


async def test_a_hold_is_all_or_nothing(client, db_url: str) -> None:
    event, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    bea = await buyer(db_url, "bea@example.com")
    s1, s2, s3 = (s["id"] for s in seats[:3])
    assert (await hold(client, ana, event["id"], [s1, s2])).status_code == 201
    assert_problem(await hold(client, bea, event["id"], [s3, s2]), 409)
    assert (await statuses(client, event["id"]))[s3] == "available", (
        "a hold with one taken seat must hold none of its seats"
    )
    assert_problem(await hold(client, ana, event["id"], [s2]), 409)  # your own hold counts too
    assert (await hold(client, bea, event["id"], [s3])).status_code == 201


async def test_hold_input_is_checked(client, db_url: str) -> None:
    event, seats = await event_on_sale(
        client, db_url, [{"name": "S", "rows": ["A", "B"], "seatsPerRow": 6, "priceCents": 100}]
    )
    other, other_seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    ids = [s["id"] for s in seats]
    assert_problem(await hold(client, ana, event["id"], []), 400)
    assert_problem(await hold(client, ana, event["id"], [ids[0], ids[0]]), 400)
    assert_problem(await hold(client, ana, event["id"], ids[:11]), 400)  # at most 10 per hold
    for wrong in [other_seats[0]["id"], "not-a-seat"]:
        body = assert_problem(await hold(client, ana, event["id"], [ids[1], wrong]), 422)
        assert body["type"] == PROBLEM_BASE + "seat-not-in-event", (
            f"a seat id that isn't a seat of this event is 422 seat-not-in-event: {body}"
        )
    assert await count(db_url, "holds") == 0
    assert set((await statuses(client, event["id"])).values()) == {"available"}


async def test_only_buyers_hold_and_only_events_on_sale(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    ana = await buyer(db_url, "ana@example.com")
    event, seats = await event_on_sale(client, db_url)
    seat = [seats[0]["id"]]
    assert_problem(await hold(client, olu, event["id"], seat), 403)
    assert_problem(await hold(client, {}, event["id"], seat), 401)
    draft = await make_event(
        client, olu, sections=[{"name": "S", "rows": ["A"], "seatsPerRow": 2, "priceCents": 1}]
    )
    draft_seats = (await client.get(f"/events/{draft['id']}/seats", headers=olu)).json()["items"]
    assert_problem(await hold(client, ana, draft["id"], [draft_seats[0]["id"]]), 404)
    await fetch(
        db_url,
        "UPDATE events SET starts_at = now() - interval '1 minute' WHERE id::text = $1",
        event["id"],
    )
    assert_problem(await hold(client, ana, event["id"], seat), 409)
    other, other_seats = await event_on_sale(client, db_url)
    await fetch(db_url, "UPDATE events SET status = 'cancelled' WHERE id::text = $1", other["id"])
    assert_problem(await hold(client, ana, other["id"], [other_seats[0]["id"]]), 409)
    assert await count(db_url, "holds") == 0


async def test_only_the_owner_releases_a_hold(client, db_url: str) -> None:
    event, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    bea = await buyer(db_url, "bea@example.com")
    held = (await hold(client, ana, event["id"], [seats[0]["id"]])).json()
    assert_problem(await client.delete(f"/holds/{held['id']}", headers=bea), 404)
    assert (await statuses(client, event["id"]))[seats[0]["id"]] == "held"
    r = await client.delete(f"/holds/{held['id']}", headers=ana)
    assert r.status_code == 204, r.text
    assert (await statuses(client, event["id"]))[seats[0]["id"]] == "available"
    body = assert_problem(await client.delete(f"/holds/{held['id']}", headers=ana), 409)
    assert body["type"] == PROBLEM_BASE + "hold-released", body
    assert_problem(await client.delete(f"/holds/{held['id']}", headers=bea), 404)
    assert_problem(await client.delete("/holds/not-a-hold", headers=ana), 404)


async def test_an_expired_hold_frees_its_seats_on_the_next_read_and_write(
    client, db_url: str
) -> None:
    event, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    bea = await buyer(db_url, "bea@example.com")
    wanted = [seats[0]["id"], seats[1]["id"]]
    held = (await hold(client, ana, event["id"], wanted)).json()
    await expire_hold(db_url, held["id"])
    seen = await statuses(client, event["id"])
    assert [seen[s] for s in wanted] == ["available", "available"], (
        "an expired hold is over: the seat map shows its seats available, with no job needed"
    )
    r = await hold(client, bea, event["id"], wanted)
    assert r.status_code == 201, (
        f"an expired hold must not block a new one: {r.status_code} {r.text}"
    )
    seen = await statuses(client, event["id"])
    assert [seen[s] for s in wanted] == ["held", "held"]
