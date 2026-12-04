"""The reference suite: what the grader's planted bugs break, checked through the API."""

import asyncio
import secrets

from tests.conftest import browser, buyer, event_on_sale, sql


async def _hold(client, headers, event_id: str, seat_ids: list[str]):
    return await client.post(
        f"/events/{event_id}/holds", json={"seatIds": seat_ids}, headers=headers
    )


async def _checkout(client, headers, hold_id: str, key: str | None = None):
    return await client.post(
        "/checkout",
        json={"holdId": hold_id},
        headers={**headers, "Idempotency-Key": key or secrets.token_urlsafe(12)},
    )


async def test_ten_buyers_racing_for_one_seat_get_one_hold(api, db_url) -> None:
    async with browser(api) as c:
        for _ in range(3):
            event_id, seats = await event_on_sale(c, db_url)
            people = [await buyer(db_url) for _ in range(10)]
            results = await asyncio.gather(
                *(_hold(c, p, event_id, [seats[0]["id"], seats[1]["id"]]) for p in people)
            )
            assert sorted(r.status_code for r in results) == [201] + [409] * 9


async def test_a_hold_is_all_or_nothing(client, db_url) -> None:
    event_id, seats = await event_on_sale(client, db_url)
    ana, bea = await buyer(db_url), await buyer(db_url)
    assert (await _hold(client, ana, event_id, [seats[0]["id"]])).status_code == 201
    r = await _hold(client, bea, event_id, [seats[1]["id"], seats[0]["id"]])
    assert r.status_code == 409
    seat_map = (await client.get(f"/events/{event_id}/seats")).json()["items"]
    assert {s["id"]: s["status"] for s in seat_map}[seats[1]["id"]] == "available"


async def test_checkout_sells_at_the_server_price(client, db_url) -> None:
    event_id, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url)
    held = (await _hold(client, ana, event_id, [seats[0]["id"], seats[1]["id"]])).json()
    r = await _checkout(client, ana, held["id"])
    assert r.status_code == 201, r.text
    assert r.json()["totalCents"] == 3000 and len(r.json()["tickets"]) == 2


async def test_orders_belong_to_their_buyer(client, db_url) -> None:
    event_id, seats = await event_on_sale(client, db_url)
    ana, bea = await buyer(db_url), await buyer(db_url)
    held = (await _hold(client, ana, event_id, [seats[0]["id"]])).json()
    order = (await _checkout(client, ana, held["id"])).json()
    assert (await client.get(f"/orders/{order['id']}", headers=ana)).status_code == 200
    assert (await client.get(f"/orders/{order['id']}", headers=bea)).status_code == 404
    assert (await client.get("/orders", headers=bea)).json()["items"] == []


async def test_a_retry_with_the_same_key_replays_the_order(client, db_url) -> None:
    event_id, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url)
    held = (await _hold(client, ana, event_id, [seats[0]["id"]])).json()
    first = await _checkout(client, ana, held["id"], key="retry-1")
    again = await _checkout(client, ana, held["id"], key="retry-1")
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    assert (await sql(db_url, "SELECT count(*) AS n FROM orders"))[0]["n"] == 1


async def test_an_expired_hold_cannot_be_checked_out(client, db_url) -> None:
    event_id, seats = await event_on_sale(client, db_url)
    ana = await buyer(db_url)
    held = (await _hold(client, ana, event_id, [seats[0]["id"]])).json()
    await sql(
        db_url,
        "UPDATE holds SET expires_at = now() - interval '1 minute' WHERE id::text = $1",
        held["id"],
    )
    assert (await _checkout(client, ana, held["id"])).status_code == 409
    assert (await sql(db_url, "SELECT count(*) AS n FROM orders"))[0]["n"] == 0
