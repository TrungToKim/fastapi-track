"""Probes: the test and the app share one transaction, and nothing reaches the database."""

from sqlalchemy import text
from tests.probe_helpers import EVENT, add_user, bearer, committed_counts, counts, within

ZERO = {"users": 0, "events": 0, "bookings": 0}


async def test_the_app_sees_rows_the_test_flushed(client, db_session, app) -> None:
    """A user the test flushed (not committed) can call the API: the app's session is on the
    test's connection, inside its transaction."""
    user_id = await add_user(db_session, "olu@example.com")
    me = await within(client.get("/users/me", headers=bearer(app, user_id, ["events:write"])))
    assert me.status_code == 200, (
        f"GET /users/me with a token for a user the test flushed gave {me.status_code}: the app "
        "doesn't see the test's transaction."
    )
    r = await within(
        client.post("/events", json=EVENT, headers=bearer(app, user_id, ["events:write"]))
    )
    assert r.status_code == 201, r.text


async def test_the_test_sees_rows_the_app_committed(client, db_session) -> None:
    """After a request commits, the test's session sees the row (same transaction)."""
    r = await within(
        client.post(
            "/auth/signup",
            json={"email": "ada@example.com", "password": "long-enough", "role": "buyer"},
        )
    )
    assert r.status_code == 201, r.text
    assert (await counts(db_session))["users"] == 1


async def test_an_app_rollback_keeps_what_the_test_set_up(client, db_session) -> None:
    """A 409 makes the app roll back. That undoes the request's own work only: the user the test
    flushed before is still there, and the next request works."""
    await add_user(db_session, "taken@example.com", role="buyer")
    dup = await within(
        client.post(
            "/auth/signup",
            json={"email": "taken@example.com", "password": "long-enough", "role": "buyer"},
        )
    )
    assert dup.status_code == 409, dup.text
    assert (await counts(db_session))["users"] == 1, (
        "The app's rollback also removed the user the test had set up. Give the app's session "
        'join_transaction_mode="create_savepoint" so its rollback goes back to a SAVEPOINT.'
    )
    ok = await within(
        client.post(
            "/auth/signup",
            json={"email": "new@example.com", "password": "long-enough", "role": "buyer"},
        )
    )
    assert ok.status_code == 201, ok.text


async def test_nothing_the_app_commits_reaches_the_database(client, db_url) -> None:
    """The app calls commit(), but a separate connection still sees empty tables."""
    r = await within(
        client.post(
            "/auth/signup",
            json={"email": "kim@example.com", "password": "long-enough", "role": "buyer"},
        )
    )
    assert r.status_code == 201, r.text
    assert await committed_counts(db_url) == ZERO, (
        "The app's commit reached the database. Its session must join the test's outer "
        "transaction, which is rolled back after the test."
    )


async def test_a_later_test_sees_none_of_it(db_session, db_url) -> None:
    """Every earlier test wrote rows. This one must start with empty tables."""
    assert await counts(db_session) == ZERO, (
        f"Rows from earlier tests are visible: {await counts(db_session)}. Each test needs its own "
        "transaction, rolled back at the end (function-scoped db_session and app)."
    )
    assert await committed_counts(db_url) == ZERO, "Earlier tests committed rows."


async def test_writing_again_after_a_clean_start(client, db_session, app) -> None:
    """The same writes again: ids and unique emails don't clash with earlier tests."""
    user_id = await add_user(db_session, "olu@example.com")
    r = await within(
        client.post("/events", json=EVENT, headers=bearer(app, user_id, ["events:write"]))
    )
    assert r.status_code == 201, r.text
    assert (await counts(db_session))["events"] == 1


async def test_and_clean_again(db_session, db_url) -> None:
    assert await counts(db_session) == ZERO
    assert await committed_counts(db_url) == ZERO


async def test_no_connection_is_left_behind(db_session) -> None:
    """After the earlier tests, no other connection to the test database is still open: every
    test's connection went back to the pool (or was closed), and every app's engine was disposed."""
    rows = (
        await db_session.execute(
            text(
                "SELECT coalesce(state, '?'), count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid() GROUP BY 1"
            )
        )
    ).all()
    others = {state: n for state, n in rows}
    # A session-scoped engine may keep a connection or two idle in its pool: that's fine.
    leaked = {state: n for state, n in others.items() if state != "idle" or n > 2}
    assert not leaked, (
        f"Other connections to the test database are still open: {others}. A connection that "
        "isn't closed (or a transaction not rolled back, or an engine not disposed) leaks from "
        "each test: use `async with` for connections and clients, and dispose engines."
    )
