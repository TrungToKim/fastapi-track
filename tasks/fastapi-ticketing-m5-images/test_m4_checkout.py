"""Milestone 4: checkout turns a live hold into a paid order, once per Idempotency-Key."""

from conftest import (
    PROBLEM_BASE,
    assert_problem,
    buyer,
    checkout,
    count,
    event_on_sale,
    expire_hold,
    fetch,
    hold,
    organiser,
    sold_seat_ids,
    statuses,
)


async def _held(client, db_url: str, email: str = "ana@example.com", n: int = 2):
    event, seats = await event_on_sale(client, db_url)
    headers = await buyer(db_url, email)
    chosen = [seats[0], seats[-1]][:n]  # one Balcony seat (2500) and one Stalls seat (4500)
    r = await hold(client, headers, event["id"], [s["id"] for s in chosen])
    assert r.status_code == 201, r.text
    return event, chosen, headers, r.json()


async def test_checkout_sells_the_held_seats_at_the_server_price(client, db_url: str) -> None:
    event, chosen, ana, held = await _held(client, db_url)
    r = await client.post(
        "/checkout",
        json={"holdId": held["id"], "totalCents": 1, "priceCents": 1},
        headers={**ana, "Idempotency-Key": "order-1"},
    )
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["status"] == "paid" and isinstance(order["id"], str), order
    assert order["totalCents"] == sum(s["priceCents"] for s in chosen) == 7000, (
        f"the total comes from the seat prices in the database, never from the request: {order}"
    )
    assert order["eventId"] == event["id"], order
    tickets = order["tickets"]
    assert sorted(t["seatId"] for t in tickets) == sorted(s["id"] for s in chosen), order
    assert sorted(t["priceCents"] for t in tickets) == [2500, 4500], order
    seen = await statuses(client, event["id"])
    assert [seen[s["id"]] for s in chosen] == ["sold", "sold"]
    assert sorted(await sold_seat_ids(db_url)) == sorted(s["id"] for s in chosen)
    body = assert_problem(await client.delete(f"/holds/{held['id']}", headers=ana), 409)
    assert body["type"] == PROBLEM_BASE + "hold-used", body
    body = assert_problem(await checkout(client, ana, held["id"], key="order-2"), 409)
    assert body["type"] == PROBLEM_BASE + "hold-used", (
        f"a hold checked out with another key is 409 hold-used: {body}"
    )
    assert await count(db_url, "orders") == 1


async def test_a_released_hold_cannot_be_checked_out(client, db_url: str) -> None:
    event, chosen, ana, held = await _held(client, db_url)
    bea = await buyer(db_url, "bea@example.com")
    assert (await client.delete(f"/holds/{held['id']}", headers=ana)).status_code == 204
    body = assert_problem(await checkout(client, ana, held["id"]), 409)
    assert body["type"] == PROBLEM_BASE + "hold-released", (
        f"keep a released hold as a state: its checkout is 409 hold-released, got {body}"
    )
    assert_problem(await checkout(client, bea, held["id"]), 404)
    assert await count(db_url, "orders") == 0 and await sold_seat_ids(db_url) == []
    seen = await statuses(client, event["id"])
    assert [seen[s["id"]] for s in chosen] == ["available", "available"]


async def test_the_idempotency_key_is_required(client, db_url: str) -> None:
    _, _, ana, held = await _held(client, db_url)
    assert_problem(await client.post("/checkout", json={"holdId": held["id"]}, headers=ana), 400)
    r = await client.post(
        "/checkout", json={"holdId": held["id"]}, headers={**ana, "Idempotency-Key": "k" * 256}
    )
    assert_problem(r, 400)
    assert await count(db_url, "orders") == 0


async def test_a_retry_with_the_same_key_replays_the_same_response(client, db_url: str) -> None:
    _, _, ana, held = await _held(client, db_url)
    first = await checkout(client, ana, held["id"], key="retry-me")
    second = await checkout(client, ana, held["id"], key="retry-me")
    assert first.status_code == 201, first.text
    assert second.status_code == first.status_code and second.json() == first.json(), (
        "the same Idempotency-Key and body must give the same response, not a second order or "
        f"an error: {second.status_code} {second.text}"
    )
    assert await count(db_url, "orders") == 1


async def test_the_same_key_with_another_body_is_422(client, db_url: str) -> None:
    event, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    first = (await hold(client, ana, event["id"], [seats[0]["id"]])).json()
    second = (await hold(client, ana, event["id"], [seats[1]["id"]])).json()
    assert (await checkout(client, ana, first["id"], key="one-key")).status_code == 201
    assert_problem(await checkout(client, ana, second["id"], key="one-key"), 422)
    assert (await statuses(client, event["id"]))[seats[1]["id"]] == "held", (
        "the refused request must not touch the other hold"
    )
    assert (await checkout(client, ana, second["id"], key="two-key")).status_code == 201


async def test_keys_belong_to_one_buyer(client, db_url: str) -> None:
    event, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    bea = await buyer(db_url, "bea@example.com")
    a = (await hold(client, ana, event["id"], [seats[0]["id"]])).json()
    b = (await hold(client, bea, event["id"], [seats[1]["id"]])).json()
    ana_order = (await checkout(client, ana, a["id"], key="shared-key")).json()
    r = await checkout(client, bea, b["id"], key="shared-key")
    assert r.status_code == 201, r.text
    assert r.json()["id"] != ana_order["id"], (
        "another buyer's request with the same key is a different request: never replay "
        "someone else's order"
    )
    assert [t["seatId"] for t in r.json()["tickets"]] == [seats[1]["id"]]


async def test_someone_elses_hold_is_404_and_an_expired_one_409(client, db_url: str) -> None:
    event, chosen, ana, held = await _held(client, db_url)
    bea = await buyer(db_url, "bea@example.com")
    assert_problem(await checkout(client, bea, held["id"]), 404)
    assert_problem(await checkout(client, ana, "not-a-hold"), 404)
    await expire_hold(db_url, held["id"])
    body = assert_problem(await checkout(client, ana, held["id"]), 409)
    assert body["type"] == PROBLEM_BASE + "hold-expired", body
    assert await count(db_url, "orders") == 0 and await sold_seat_ids(db_url) == []


async def test_a_cancelled_event_sells_nothing(client, db_url: str) -> None:
    event, _, ana, held = await _held(client, db_url)
    await fetch(db_url, "UPDATE events SET status = 'cancelled' WHERE id::text = $1", event["id"])
    assert_problem(await checkout(client, ana, held["id"]), 409)
    assert await count(db_url, "orders") == 0


async def test_a_sold_seat_cannot_be_held(client, db_url: str) -> None:
    event, chosen, ana, held = await _held(client, db_url, n=1)
    assert (await checkout(client, ana, held["id"])).status_code == 201
    bea = await buyer(db_url, "bea@example.com")
    assert_problem(await hold(client, bea, event["id"], [chosen[0]["id"]]), 409)


async def test_orders_are_private(client, db_url: str) -> None:
    event, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url, "ana@example.com")
    bea = await buyer(db_url, "bea@example.com")
    assert_problem(await client.get("/orders/not-an-order", headers=ana), 404)
    made = []
    for seat in seats[:3]:
        h = (await hold(client, ana, event["id"], [seat["id"]])).json()
        made.append((await checkout(client, ana, h["id"])).json())
    r = await client.get(f"/orders/{made[0]['id']}", headers=ana)
    assert r.status_code == 200 and r.json() == made[0], r.text
    assert_problem(await client.get(f"/orders/{made[0]['id']}", headers=bea), 404)
    assert_problem(
        await client.get("/orders", headers=await organiser(db_url, "o2@example.com")), 403
    )
    assert (await client.get("/orders", headers=bea)).json() == {"items": [], "nextCursor": None}
    seen: list[str] = []
    cursor = None
    for _ in range(5):
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = (await client.get("/orders", params=params, headers=ana)).json()
        seen += [o["id"] for o in page["items"]]
        cursor = page["nextCursor"]
        if cursor is None:
            break
    assert sorted(seen) == sorted(o["id"] for o in made) and len(seen) == 3, seen
