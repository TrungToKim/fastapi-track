"""Milestone 2: the migrations build the schema, and the database itself refuses bad rows.

These tests write with plain SQL, past your app: only constraints in the database can stop them.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from conftest import alembic_config, drop_database, fetch, new_database, server_url, sqlstate

UNIQUE, FOREIGN_KEY, NOT_NULL, CHECK = "23505", "23503", "23502", "23514"


async def _ids(db_url: str) -> tuple[Any, Any, Any]:
    """An organiser, a venue and an event, made with SQL. Returns their ids as the database gives
    them (whatever their type), to pass back as parameters."""
    [user] = await fetch(
        db_url,
        "INSERT INTO users (email, role) VALUES ('olu@example.com', 'organiser') RETURNING id",
    )
    [venue] = await fetch(
        db_url,
        "INSERT INTO venues (organiser_id, name, city) VALUES ($1, 'Hall', 'Pune') RETURNING id",
        user["id"],
    )
    [event] = await fetch(
        db_url,
        "INSERT INTO events (venue_id, title, starts_at, status) "
        "VALUES ($1, 'Gig', now() + interval '30 days', 'draft') RETURNING id",
        venue["id"],
    )
    return user["id"], venue["id"], event["id"]


async def _deleted_id(db_url: str, table: str, insert: str, *args: Any) -> Any:
    """The id of a row that existed and is gone: an id that is valid but refers to nothing."""
    [row] = await fetch(db_url, insert + " RETURNING id", *args)
    await fetch(db_url, f"DELETE FROM {table} WHERE id = $1", row["id"])
    return row["id"]


async def _column_type(db_url: str, table: str, column: str) -> str | None:
    rows = await fetch(
        db_url,
        "SELECT data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1 AND column_name = $2",
        table,
        column,
    )
    return rows[0]["data_type"] if rows else None


@pytest.mark.parametrize(
    ("table", "column", "types"),
    [
        ("users", "email", {"text", "character varying", "USER-DEFINED"}),
        ("users", "password_hash", {"text", "character varying"}),
        ("users", "role", {"text", "character varying", "USER-DEFINED"}),
        ("users", "email_verified", {"boolean"}),
        ("venues", "organiser_id", None),
        ("venues", "name", {"text", "character varying"}),
        ("venues", "city", {"text", "character varying"}),
        ("events", "venue_id", None),
        ("events", "title", {"text", "character varying"}),
        ("events", "starts_at", {"timestamp with time zone"}),
        ("events", "status", {"text", "character varying", "USER-DEFINED"}),
        ("seats", "event_id", None),
        ("seats", "section", {"text", "character varying"}),
        ("seats", "row", {"text", "character varying"}),
        ("seats", "number", {"integer", "smallint", "bigint"}),
        ("seats", "price_cents", {"integer", "bigint"}),
    ],
)
async def test_the_migrations_create_the_columns(
    db_url: str, table: str, column: str, types: set[str] | None
) -> None:
    found = await _column_type(db_url, table, column)
    assert found is not None, f"{table}.{column} is missing: write it in a migration"
    if types is not None:
        assert found in types, f"{table}.{column} is {found}, expected one of {sorted(types)}"


async def test_emails_are_unique_whatever_their_case(db_url: str) -> None:
    insert = "INSERT INTO users (email, role) VALUES ($1, 'buyer')"
    assert await sqlstate(db_url, insert, "ana@example.com") is None
    assert await sqlstate(db_url, insert, "ana@example.com") == UNIQUE
    assert await sqlstate(db_url, insert, "ANA@Example.com") is not None, (
        "users.email must be unique whatever its case: a UNIQUE index on lower(email), citext, "
        "or a CHECK that emails are stored lowercased"
    )


async def test_users_need_a_known_role_and_an_email(db_url: str) -> None:
    assert await sqlstate(db_url, "INSERT INTO users (email, role) VALUES ('a@x.io', 'admin')") in {
        CHECK,
        "22P02",  # an enum type refuses the value as invalid input
    }
    assert await sqlstate(db_url, "INSERT INTO users (email, role) VALUES (NULL, 'buyer')") == (
        NOT_NULL
    )
    assert await sqlstate(db_url, "INSERT INTO users (email) VALUES ('b@x.io')") == NOT_NULL
    [row] = await fetch(
        db_url, "INSERT INTO users (email, role) VALUES ('c@x.io', 'buyer') RETURNING *"
    )
    assert row["email_verified"] is False, "a new user's email is not verified (default false)"
    assert row["password_hash"] is None, "password_hash is NULL for accounts without a password"


async def test_venues_belong_to_an_existing_user(db_url: str) -> None:
    user_id, _, _ = await _ids(db_url)
    gone = await _deleted_id(
        db_url, "users", "INSERT INTO users (email, role) VALUES ('gone@example.com', 'organiser')"
    )
    insert = "INSERT INTO venues (organiser_id, name, city) VALUES ($1, $2, 'Pune')"
    assert await sqlstate(db_url, insert, gone, "Hall") == FOREIGN_KEY
    assert await sqlstate(db_url, insert, user_id, None) == NOT_NULL


async def test_events_need_a_venue_a_title_a_start_and_a_known_status(db_url: str) -> None:
    _, venue_id, _ = await _ids(db_url)
    insert = "INSERT INTO events (venue_id, title, starts_at, status) VALUES ($1, $2, $3, $4)"
    later = datetime.now(UTC) + timedelta(days=9)
    assert await sqlstate(db_url, insert, venue_id, "Gig", later, "sold-out") in {CHECK, "22P02"}
    assert await sqlstate(db_url, insert, venue_id, None, later, "draft") == NOT_NULL
    assert await sqlstate(db_url, insert, venue_id, "Gig", None, "draft") == NOT_NULL
    [owner] = await fetch(db_url, "SELECT organiser_id FROM venues WHERE id = $1", venue_id)
    unknown_venue = await _deleted_id(
        db_url,
        "venues",
        "INSERT INTO venues (organiser_id, name, city) VALUES ($1, 'Gone', 'Pune')",
        owner["organiser_id"],
    )
    assert await sqlstate(db_url, insert, unknown_venue, "Gig", later, "draft") == FOREIGN_KEY
    for status in ["draft", "published", "cancelled"]:
        assert await sqlstate(db_url, insert, venue_id, "Gig", later, status) is None, status


async def test_seats_are_unique_per_event_and_never_have_a_negative_price(db_url: str) -> None:
    _, venue_id, event_id = await _ids(db_url)
    insert = (
        'INSERT INTO seats (event_id, section, "row", number, price_cents) '
        "VALUES ($1, $2, $3, $4, $5)"
    )
    assert await sqlstate(db_url, insert, event_id, "Stalls", "A", 1, 4500) is None
    assert await sqlstate(db_url, insert, event_id, "Stalls", "A", 1, 3000) == UNIQUE, (
        "a seat (section, row, number) exists once per event: UNIQUE (event_id, section, row, "
        "number)"
    )
    assert await sqlstate(db_url, insert, event_id, "Stalls", "A", 2, -1) == CHECK, (
        "CHECK (price_cents >= 0)"
    )
    assert await sqlstate(db_url, insert, event_id, "Stalls", "A", 3, 0) is None, "free is fine"
    assert await sqlstate(db_url, insert, event_id, None, "A", 4, 100) == NOT_NULL
    assert await sqlstate(db_url, insert, event_id, "Stalls", "A", 5, None) == NOT_NULL
    unknown_event = await _deleted_id(
        db_url,
        "events",
        "INSERT INTO events (venue_id, title, starts_at, status) "
        "VALUES ($1, 'Gone', now() + interval '9 days', 'draft')",
        venue_id,
    )
    assert await sqlstate(db_url, insert, unknown_event, "Stalls", "A", 1, 100) == FOREIGN_KEY
    [other] = await fetch(
        db_url,
        "INSERT INTO events (venue_id, title, starts_at, status) "
        "VALUES ($1, 'Other', now() + interval '9 days', 'draft') RETURNING id",
        venue_id,
    )
    assert await sqlstate(db_url, insert, other["id"], "Stalls", "A", 1, 4500) is None, (
        "the same seat in another event is a different seat"
    )


def test_the_migrations_go_down_to_nothing_and_up_again() -> None:
    name = new_database()
    url = server_url().set(database=name).render_as_string(hide_password=False)
    try:
        cfg = alembic_config(url)
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        tables = asyncio.run(
            fetch(
                url,
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename <> 'alembic_version'",
            )
        )
        assert tables == [], (
            f"`alembic downgrade base` must drop every table, left: {[t[0] for t in tables]}"
        )
        command.upgrade(cfg, "head")
        tables = asyncio.run(
            fetch(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        assert {"users", "venues", "events", "seats"} <= {t[0] for t in tables}
    finally:
        drop_database(name)
