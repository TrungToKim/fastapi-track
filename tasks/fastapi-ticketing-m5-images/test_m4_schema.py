"""Milestone 4: orders and tickets, with the money and "sold once" rules in the database."""

from typing import Any

from conftest import fetch, sqlstate, tickets_table

UNIQUE, CHECK = "23505", "23514"


async def _world(db_url: str) -> dict[str, Any]:
    """Two buyers, an event with three seats, made with SQL. Returns the ids as the database
    gives them (whatever their type), to pass back as parameters."""
    ids: dict[str, Any] = {}
    for name, role in [("olu", "organiser"), ("ana", "buyer"), ("bea", "buyer")]:
        [row] = await fetch(
            db_url,
            "INSERT INTO users (email, role) VALUES ($1, $2) RETURNING id",
            f"{name}@example.com",
            role,
        )
        ids[name] = row["id"]
    [venue] = await fetch(
        db_url,
        "INSERT INTO venues (organiser_id, name, city) VALUES ($1, 'Hall', 'Pune') RETURNING id",
        ids["olu"],
    )
    [event] = await fetch(
        db_url,
        "INSERT INTO events (venue_id, title, starts_at, status) VALUES "
        "($1, 'Gig', now() + interval '9 days', 'published') RETURNING id",
        venue["id"],
    )
    ids["event"] = event["id"]
    for n in (1, 2, 3):
        [seat] = await fetch(
            db_url,
            'INSERT INTO seats (event_id, section, "row", number, price_cents) '
            "VALUES ($1, 'Stalls', 'A', $2, 4500) RETURNING id",
            event["id"],
            n,
        )
        ids[f"seat{n}"] = seat["id"]
    return ids


INSERT_ORDER = (
    "INSERT INTO orders (buyer_id, event_id, idempotency_key, request_hash, status, total_cents) "
    "VALUES ($1, $2, $3, $4, $5, $6)"
)


async def _order(db_url: str, ids: dict[str, Any], buyer: str, key: str) -> Any:
    [row] = await fetch(
        db_url,
        INSERT_ORDER + " RETURNING id",
        ids[buyer],
        ids["event"],
        key,
        "h" * 64,
        "paid",
        4500,
    )
    return row["id"]


async def test_order_columns(db_url: str) -> None:
    rows = await fetch(
        db_url,
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'orders'",
    )
    columns = {r["column_name"]: r["data_type"] for r in rows}
    for name in ["buyer_id", "idempotency_key", "status", "total_cents", "request_hash"]:
        assert name in columns, f"orders.{name} is missing: {sorted(columns)}"
    assert columns["total_cents"] in {"integer", "bigint"}, "money is integer cents"
    rows = await fetch(
        db_url,
        "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = 'holds' AND column_name = 'expires_at'",
    )
    assert [r["data_type"] for r in rows] == ["timestamp with time zone"], "holds.expires_at"


async def test_an_idempotency_key_is_unique_per_buyer(db_url: str) -> None:
    ids = await _world(db_url)
    args = (ids["event"], "key-1", "h" * 64, "paid", 4500)
    assert await sqlstate(db_url, INSERT_ORDER, ids["ana"], *args) is None
    assert await sqlstate(db_url, INSERT_ORDER, ids["ana"], *args) == UNIQUE, (
        "UNIQUE (buyer_id, idempotency_key): one order per key for each buyer"
    )
    assert await sqlstate(db_url, INSERT_ORDER, ids["bea"], *args) is None, (
        "another buyer's key is a different key: the UNIQUE is per buyer, not global"
    )


async def test_orders_are_paid_and_never_negative(db_url: str) -> None:
    ids = await _world(db_url)
    base = (ids["ana"], ids["event"])
    assert await sqlstate(db_url, INSERT_ORDER, *base, "k1", "h" * 64, "refunded", 100) in {
        CHECK,
        "22P02",
    }
    assert await sqlstate(db_url, INSERT_ORDER, *base, "k2", "h" * 64, "paid", -1) == CHECK


async def test_a_seat_is_sold_once(db_url: str) -> None:
    ids = await _world(db_url)
    table = await tickets_table(db_url)
    insert = f'INSERT INTO "{table}" (order_id, seat_id, price_cents) VALUES ($1, $2, $3)'
    first = await _order(db_url, ids, "ana", "k1")
    second = await _order(db_url, ids, "bea", "k2")
    assert await sqlstate(db_url, insert, first, ids["seat1"], 4500) is None
    assert await sqlstate(db_url, insert, second, ids["seat1"], 4500) == UNIQUE, (
        f"UNIQUE ({table}.seat_id): the database itself must refuse to sell a seat twice"
    )
    assert await sqlstate(db_url, insert, second, ids["seat2"], -5) == CHECK, "price_cents >= 0"
    assert await sqlstate(db_url, insert, second, ids["seat2"], 4500) is None
