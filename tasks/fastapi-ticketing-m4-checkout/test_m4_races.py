"""Milestone 4: never oversell. Real concurrent requests on real PostgreSQL.

Each request runs in its own session on its own connection, and they all start at once
(asyncio.gather): a check-then-write without a lock or a conditional write lets two of them see
the same seat free. Every race runs several rounds, so a lucky ordering can't hide the bug.
"""

import asyncio
import secrets

import asyncpg
import pytest
from conftest import (
    browser,
    buyer,
    checkout,
    count,
    dsn,
    event_on_sale,
    expire_hold,
    fetch,
    hold,
    sold_seat_ids,
    statuses,
)

ROUNDS = 3
BUYERS = 10


async def _buyers(db_url: str, n: int) -> list[dict[str, str]]:
    tag = secrets.token_hex(3)
    return [await buyer(db_url, f"b{i}-{tag}@example.com") for i in range(n)]


async def test_buyers_racing_for_the_same_seats_get_one_winner(api, db_url: str) -> None:
    async with browser(api) as c:
        for _ in range(ROUNDS):
            event, seats = await event_on_sale(c, db_url)
            wanted = [seats[2]["id"], seats[5]["id"]]
            people = await _buyers(db_url, BUYERS)
            results = await asyncio.gather(*(hold(c, p, event["id"], wanted) for p in people))
            codes = sorted(r.status_code for r in results)
            assert codes == [201] + [409] * (BUYERS - 1), (
                f"{BUYERS} buyers held the same two seats at once: expected one 201 and "
                f"{BUYERS - 1} 409, got {codes}. Lock the seat rows (SELECT ... FOR UPDATE, in id "
                "order) before checking them, or write the hold with a conditional statement whose "
                "row count you check."
            )
            seen = await statuses(c, event["id"])
            assert [seen[s] for s in wanted] == ["held", "held"]
            live = await fetch(
                db_url,
                "SELECT count(*) AS n FROM holds WHERE event_id::text = $1 AND expires_at > now()",
                event["id"],
            )
            assert live[0]["n"] == 1, "exactly one live hold may exist for those seats"


async def test_overlapping_holds_never_half_succeed(api, db_url: str) -> None:
    async with browser(api) as c:
        for _ in range(ROUNDS + 2):
            event, seats = await event_on_sale(c, db_url)
            s1, s2, s3 = seats[0]["id"], seats[1]["id"], seats[2]["id"]
            ana, bea = await _buyers(db_url, 2)
            first, second = await asyncio.gather(
                hold(c, ana, event["id"], [s1, s2]), hold(c, bea, event["id"], [s2, s3])
            )
            assert sorted([first.status_code, second.status_code]) == [201, 409], (
                first.text,
                second.text,
            )
            seen = await statuses(c, event["id"])
            if first.status_code == 201:
                assert (seen[s1], seen[s2], seen[s3]) == ("held", "held", "available"), seen
            else:
                assert (seen[s1], seen[s2], seen[s3]) == ("available", "held", "held"), seen


async def test_checkouts_of_one_hold_at_the_same_moment_sell_once(api, db_url: str) -> None:
    async with browser(api) as c:
        for _ in range(ROUNDS):
            event, seats = await event_on_sale(c, db_url)
            [ana] = await _buyers(db_url, 1)
            wanted = [seats[0]["id"], seats[1]["id"]]
            held = (await hold(c, ana, event["id"], wanted)).json()
            before = await count(db_url, "orders")
            results = await asyncio.gather(*(checkout(c, ana, held["id"]) for _ in range(6)))
            codes = sorted(r.status_code for r in results)
            assert codes == [201] + [409] * 5, (
                "6 checkouts of one hold with different keys at once: expected one 201 and five "
                f"409 hold-used (never a 500), got {codes}. Lock the hold's row."
            )
            types = {r.json()["type"].rsplit("/", 1)[-1] for r in results if r.status_code == 409}
            assert types <= {"hold-used", "seats-taken"}, types
            assert await count(db_url, "orders") == before + 1
        sold = await sold_seat_ids(db_url)
        assert len(sold) == len(set(sold)) == 2 * ROUNDS, f"every seat sold once: {sold}"


async def test_the_same_key_at_the_same_moment_makes_one_order(api, db_url: str) -> None:
    async with browser(api) as c:
        for _ in range(ROUNDS):
            event, seats = await event_on_sale(c, db_url)
            [ana] = await _buyers(db_url, 1)
            held = (await hold(c, ana, event["id"], [seats[3]["id"]])).json()
            key = secrets.token_urlsafe(12)
            before = await count(db_url, "orders")
            results = await asyncio.gather(*(checkout(c, ana, held["id"], key) for _ in range(6)))
            codes = [r.status_code for r in results]
            assert codes == [201] * 6, (
                "6 requests with one Idempotency-Key and body at once: every one must get the "
                f"order (the others wait for the first, then replay it), got {codes}: "
                f"{[r.text for r in results if r.status_code != 201][:1]}"
            )
            assert len({r.text for r in results}) == 1, "every response is the same order"
            assert await count(db_url, "orders") == before + 1


async def test_one_key_with_two_bodies_at_the_same_moment(api, db_url: str) -> None:
    async with browser(api) as c:
        for _ in range(ROUNDS):
            event, seats = await event_on_sale(c, db_url)
            [ana] = await _buyers(db_url, 1)
            first = (await hold(c, ana, event["id"], [seats[0]["id"]])).json()
            second = (await hold(c, ana, event["id"], [seats[1]["id"]])).json()
            key = secrets.token_urlsafe(12)
            results = await asyncio.gather(
                checkout(c, ana, first["id"], key), checkout(c, ana, second["id"], key)
            )
            codes = sorted(r.status_code for r in results)
            assert codes == [201, 422], (
                "one Idempotency-Key with two different bodies at once: one order (201) and one "
                f"422, never a 500 or two orders, got {codes}"
            )


async def test_an_expired_hold_loses_to_a_new_buyer(api, db_url: str) -> None:
    async with browser(api) as c:
        for _ in range(ROUNDS):
            event, seats = await event_on_sale(c, db_url)
            ana, bea = await _buyers(db_url, 2)
            wanted = [seats[4]["id"], seats[6]["id"]]
            old = (await hold(c, ana, event["id"], wanted)).json()
            await expire_hold(db_url, old["id"])
            late, fresh = await asyncio.gather(
                checkout(c, ana, old["id"]), hold(c, bea, event["id"], wanted)
            )
            assert late.status_code == 409, f"an expired hold can't be checked out: {late.text}"
            assert fresh.status_code == 201, f"its seats are free for others: {fresh.text}"
            r = await checkout(c, bea, fresh.json()["id"])
            assert r.status_code == 201, r.text
        sold = await sold_seat_ids(db_url)
        assert len(sold) == len(set(sold)) == 2 * ROUNDS, f"every seat sold once: {sold}"


@pytest.mark.time_limit(90)
async def test_a_checkout_that_waits_past_the_expiry_never_sells_a_newer_hold(api, db_url) -> None:
    """Ana's checkout starts while her hold is live; it waits (here: on the event row, which a
    second connection keeps locked) until the hold has expired and Bea has asked for the seat.
    Ana may win (her checkout got everything it needed first) or Bea may win, never both, never a
    500: check the expiry after the locks that make the seats yours, with the clock as it is then.
    """
    async with browser(api) as c:
        for _ in range(4):
            event, seats = await event_on_sale(c, db_url)
            ana, bea = await _buyers(db_url, 2)
            wanted = [seats[7]["id"]]
            old = (await hold(c, ana, event["id"], wanted)).json()
            await fetch(
                db_url,
                "UPDATE holds SET expires_at = clock_timestamp() + interval '1 second' "
                "WHERE id::text = $1",
                old["id"],
            )
            blocker = await asyncpg.connect(dsn(db_url))
            # If this test ever stalls, PostgreSQL ends the blocker's transaction by itself.
            await blocker.execute("SET idle_in_transaction_session_timeout = '20s'")
            try:
                tx = blocker.transaction()
                await tx.start()
                await blocker.execute(
                    "SELECT 1 FROM events WHERE id::text = $1 FOR UPDATE", event["id"]
                )
                late_task = asyncio.create_task(checkout(c, ana, old["id"]))
                await asyncio.sleep(1.3)  # the hold expires while the checkout may be waiting
                fresh_task = asyncio.create_task(hold(c, bea, event["id"], wanted))
                await asyncio.sleep(0.3)
                await tx.rollback()
            finally:
                await blocker.close()
            late, fresh = await late_task, await fresh_task
            codes = sorted([late.status_code, fresh.status_code])
            assert codes == [201, 409], (
                "a checkout across its hold's expiry and a new hold for the same seat: exactly one "
                f"may get it (201) and the other 409, got checkout {late.status_code} "
                f"{late.text[:200]} and hold {fresh.status_code} {fresh.text[:200]}"
            )
            if fresh.status_code == 201:
                r = await checkout(c, bea, fresh.json()["id"])
                assert r.status_code == 201, f"Bea's live hold must be hers to buy: {r.text}"
            assert (await statuses(c, event["id"]))[wanted[0]] == "sold"
        sold = await sold_seat_ids(db_url)
        assert len(sold) == len(set(sold)), f"a seat was sold twice: {sold}"
