"""The database itself enforces the rules: these tests write with plain SQL, not through your app or
Pydantic.
"""

from conftest import fetch, sql_error

UNIQUE, CHECK, FOREIGN_KEY, NOT_NULL = "23505", "23514", "23503", "23502"
# PostgreSQL 18 reports a delete blocked by an ON DELETE RESTRICT key as restrict_violation
# (23001). NO ACTION keys, and older versions, report foreign_key_violation (23503). Both mean
# the delete was refused.
RESTRICT = "23001"


async def _venue(db_url: str, name: str = "Blue Hall", capacity: int = 50) -> int:
    rows = await fetch(
        db_url,
        "INSERT INTO venues (name, city, capacity) VALUES ($1, 'Pune', $2) RETURNING id",
        name,
        capacity,
    )
    return rows[0]["id"]


async def _event(db_url: str, venue_id: int) -> int:
    rows = await fetch(
        db_url,
        "INSERT INTO events (venue_id, title, starts_at) VALUES ($1, 'Rock Night', now()) "
        "RETURNING id",
        venue_id,
    )
    return rows[0]["id"]


SEAT = "INSERT INTO seats (event_id, label, price_cents) VALUES ($1, $2, $3)"


async def test_venue_name_is_unique(db_url: str) -> None:
    await _venue(db_url)
    got = await sql_error(
        db_url, "INSERT INTO venues (name, city, capacity) VALUES ('Blue Hall', 'Goa', 10)"
    )
    assert got == UNIQUE, f"A second 'Blue Hall' must fail with a unique violation, got {got}"


async def test_venue_capacity_must_be_positive(db_url: str) -> None:
    for capacity in (0, -5):
        got = await sql_error(
            db_url,
            "INSERT INTO venues (name, city, capacity) VALUES ($1, 'Pune', $2)",
            f"Hall {capacity}",
            capacity,
        )
        assert got == CHECK, f"capacity={capacity} must fail a CHECK constraint, got {got}"
    assert (
        await sql_error(db_url, "INSERT INTO venues (name, city, capacity) VALUES ('S', 'P', 1)")
        is None
    )


async def test_columns_are_not_null(db_url: str) -> None:
    venue_id = await _venue(db_url)
    event_id = await _event(db_url, venue_id)
    cases = [
        "INSERT INTO venues (name, city, capacity) VALUES (NULL, 'Pune', 10)",
        "INSERT INTO events (venue_id, title, starts_at) VALUES (NULL, 'X', now())",
        f"INSERT INTO seats (event_id, label, price_cents) VALUES ({event_id}, 'A1', NULL)",
    ]
    for statement in cases:
        got = await sql_error(db_url, statement)
        assert got == NOT_NULL, f"{statement!r} must fail with a NOT NULL violation, got {got}"


async def test_event_needs_an_existing_venue(db_url: str) -> None:
    got = await sql_error(
        db_url, "INSERT INTO events (venue_id, title, starts_at) VALUES (999, 'X', now())"
    )
    assert got == FOREIGN_KEY, (
        f"venue_id 999 doesn't exist: expected a foreign key violation, got {got}"
    )


async def test_a_venue_with_events_cannot_be_deleted(db_url: str) -> None:
    venue_id = await _venue(db_url)
    await _event(db_url, venue_id)
    got = await sql_error(db_url, "DELETE FROM venues WHERE id = $1", venue_id)
    assert got in (RESTRICT, FOREIGN_KEY), f"Deleting a venue that has events must fail, got {got}"


async def test_deleting_an_event_deletes_its_seats(db_url: str) -> None:
    venue_id = await _venue(db_url)
    event_id = await _event(db_url, venue_id)
    await fetch(db_url, SEAT, event_id, "A1", 100)
    got = await sql_error(db_url, "DELETE FROM events WHERE id = $1", event_id)
    assert got is None, (
        f"Deleting an event must work (ON DELETE CASCADE on seats.event_id), got {got}"
    )
    left = await fetch(db_url, "SELECT count(*) AS n FROM seats")
    assert left[0]["n"] == 0, "The event's seats must be deleted with it"


async def test_seat_needs_an_existing_event(db_url: str) -> None:
    got = await sql_error(db_url, SEAT, 999, "A1", 100)
    assert got == FOREIGN_KEY, (
        f"event_id 999 doesn't exist: expected a foreign key violation, got {got}"
    )


async def test_seat_label_is_unique_per_event(db_url: str) -> None:
    venue_id = await _venue(db_url)
    first, second = await _event(db_url, venue_id), await _event(db_url, venue_id)
    await fetch(db_url, SEAT, first, "A1", 100)
    got = await sql_error(db_url, SEAT, first, "A1", 200)
    assert got == UNIQUE, (
        f"A second A1 in the same event must fail with a unique violation, got {got}"
    )
    got = await sql_error(db_url, SEAT, second, "A1", 100)
    assert got is None, f"A1 in another event is fine, got {got}"


async def test_seat_price_cannot_be_negative(db_url: str) -> None:
    venue_id = await _venue(db_url)
    event_id = await _event(db_url, venue_id)
    got = await sql_error(db_url, SEAT, event_id, "A1", -1)
    assert got == CHECK, f"price_cents=-1 must fail a CHECK constraint, got {got}"
    assert await sql_error(db_url, SEAT, event_id, "A2", 0) is None, "A free seat (0) is fine"
