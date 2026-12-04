"""Milestone 4: never oversell across two app processes on one database.

Production runs several workers or instances. These tests start your app twice with
`python -m app` and split the concurrent requests between the two processes. A lock in one
process's memory (an asyncio.Lock, a dict of seats) serialises nothing in the other: only the
database can make the decision once, with a row lock, a conditional write or a UNIQUE constraint.
"""

import asyncio
import secrets
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
from conftest import (
    all_seats,
    app_server,
    buyer,
    count,
    make_event,
    organiser,
    sold_seat_ids,
)

pytestmark = pytest.mark.time_limit(120)
ROUNDS = 3


@pytest.fixture(scope="module")
def servers(db_url: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    root = tmp_path_factory.mktemp("servers")
    with app_server(db_url, root / "a") as a, app_server(db_url, root / "b") as b:
        yield a, b


@pytest.fixture
async def clients(servers: tuple[str, str]) -> AsyncIterator[list[httpx.AsyncClient]]:
    limits = httpx.Limits(max_connections=50)
    async with (
        httpx.AsyncClient(base_url=servers[0], timeout=60, limits=limits) as a,
        httpx.AsyncClient(base_url=servers[1], timeout=60, limits=limits) as b,
    ):
        yield [a, b]


async def _event(c: httpx.AsyncClient, db_url: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    olu = await organiser(db_url, f"olu-{secrets.token_hex(3)}@example.com")
    sections = [{"name": "Stalls", "rows": ["A"], "seatsPerRow": 4, "priceCents": 1000}]
    event = await make_event(c, olu, sections=sections, publish=True)
    return event, await all_seats(c, event["id"])


async def _buyers(db_url: str, n: int) -> list[dict[str, str]]:
    tag = secrets.token_hex(3)
    return [await buyer(db_url, f"p{i}-{tag}@example.com") for i in range(n)]


async def test_two_processes_holding_the_same_seats_give_one_winner(clients, db_url) -> None:
    for _ in range(ROUNDS):
        event, seats = await _event(clients[0], db_url)
        wanted = [seats[0]["id"], seats[1]["id"]]
        people = await _buyers(db_url, 10)
        results = await asyncio.gather(
            *(
                clients[i % 2].post(
                    f"/events/{event['id']}/holds", json={"seatIds": wanted}, headers=p
                )
                for i, p in enumerate(people)
            )
        )
        codes = sorted(r.status_code for r in results)
        assert codes == [201] + [409] * 9, (
            "10 buyers held the same seats at once, through two app processes: expected one 201 "
            f"and nine 409, got {codes}. A lock in the process's memory doesn't reach the other "
            "worker: lock the seat rows in the database, or let a UNIQUE constraint decide."
        )


async def test_two_processes_checking_out_with_one_key_make_one_order(clients, db_url) -> None:
    for _ in range(ROUNDS):
        event, seats = await _event(clients[0], db_url)
        [ana] = await _buyers(db_url, 1)
        r = await clients[0].post(
            f"/events/{event['id']}/holds", json={"seatIds": [seats[2]["id"]]}, headers=ana
        )
        assert r.status_code == 201, r.text
        key = secrets.token_urlsafe(12)
        before = await count(db_url, "orders")
        results = await asyncio.gather(
            *(
                clients[i % 2].post(
                    "/checkout",
                    json={"holdId": r.json()["id"]},
                    headers={**ana, "Idempotency-Key": key},
                )
                for i in range(6)
            )
        )
        codes = [x.status_code for x in results]
        assert codes == [201] * 6 and len({x.text for x in results}) == 1, (
            "6 requests with one Idempotency-Key through two app processes: every one must get "
            f"the same order, got {codes}. Serialise one key in the database (an advisory lock, "
            "or the UNIQUE key and a re-read), not in the process."
        )
        assert await count(db_url, "orders") == before + 1


async def test_two_processes_checking_out_one_hold_sell_it_once(clients, db_url) -> None:
    for _ in range(ROUNDS):
        event, seats = await _event(clients[0], db_url)
        [ana] = await _buyers(db_url, 1)
        r = await clients[0].post(
            f"/events/{event['id']}/holds", json={"seatIds": [seats[3]["id"]]}, headers=ana
        )
        assert r.status_code == 201, r.text
        results = await asyncio.gather(
            *(
                clients[i % 2].post(
                    "/checkout",
                    json={"holdId": r.json()["id"]},
                    headers={**ana, "Idempotency-Key": secrets.token_urlsafe(12)},
                )
                for i in range(6)
            )
        )
        codes = sorted(x.status_code for x in results)
        assert codes == [201] + [409] * 5, (
            "6 checkouts of one hold through two app processes: one 201, the others 409 "
            f"hold-used (never 500), got {codes}"
        )
    sold = await sold_seat_ids(db_url)
    assert len(sold) == len(set(sold)), f"a seat was sold twice: {sold}"
