"""GET /readyz: can this instance serve right now? The database answers in time; no shutdown."""

import asyncio
import time

import pytest
from conftest import DB_PASSWORD, QueryCounter, closed_port_url

NOT_READY_DB = {"status": "not ready", "reason": "database"}


async def readyz(app, limit: float = 5.0):
    """GET /readyz, failing the test (instead of hanging) when it takes over `limit` seconds."""
    started = time.monotonic()
    try:
        r = await asyncio.wait_for(app.client.get("/readyz"), limit)
    except TimeoutError:
        pytest.fail(
            f"/readyz didn't answer within {limit} s. Put the whole check (getting a connection "
            "and SELECT 1) inside `async with asyncio.timeout(settings.readiness_timeout)`."
        )
    return r, time.monotonic() - started


async def test_ready_when_the_database_answers(running, db_url: str) -> None:
    app = await running(db_url)
    with QueryCounter(app.engine) as q:
        r, _ = await readyz(app)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ready"}
    assert r.headers.get("cache-control") == "no-store"
    assert q.statements, "readiness must really ask the database (SELECT 1), not just answer 200"


async def test_not_ready_when_the_database_refuses(running) -> None:
    app = await running(closed_port_url())
    r, _ = await readyz(app)
    assert r.status_code == 503, f"database down: expected 503, got {r.status_code}"
    assert r.json() == NOT_READY_DB
    assert r.headers.get("cache-control") == "no-store"


async def test_the_error_stays_out_of_the_response(running) -> None:
    url = closed_port_url()
    app = await running(url)
    r, _ = await readyz(app)
    assert r.json() == NOT_READY_DB, "send the fixed body only; the reason goes to the log"
    port = url.rsplit(":", 1)[1].split("/")[0]
    everything = r.text + " ".join(f"{k}: {v}" for k, v in r.headers.items())
    for leak in (DB_PASSWORD, port, "Errno", "refused"):
        assert leak not in everything, f"the response gives away {leak!r}"


async def test_a_hung_database_times_out_with_the_configured_timeout(
    running, black_hole_url: str
) -> None:
    app = await running(black_hole_url, readiness_timeout=0.3)
    r, took = await readyz(app)
    assert r.status_code == 503 and r.json() == NOT_READY_DB
    assert took < 0.9, (
        f"readiness_timeout is 0.3 s, but /readyz took {took:.2f} s. Use "
        "settings.readiness_timeout, not a fixed number."
    )


async def test_the_timeout_is_not_cut_short(running, black_hole_url: str) -> None:
    app = await running(black_hole_url, readiness_timeout=2.0)
    r, took = await readyz(app)
    assert r.status_code == 503
    assert took >= 1.7, f"readiness_timeout is 2 s, but /readyz gave up after {took:.2f} s"


async def test_a_full_pool_counts_as_not_ready_and_recovery_is_seen(running, db_url: str) -> None:
    app = await running(db_url, readiness_timeout=0.3)
    assert (await readyz(app))[0].status_code == 200
    held = [await app.engine.connect() for _ in range(2)]  # the whole pool (2, no overflow)
    try:
        r, took = await readyz(app)
        assert r.status_code == 503, (
            "with every pooled connection taken, the check can't run: expected 503"
        )
        assert took < 0.9, (
            f"/readyz waited {took:.2f} s for a pool slot. The timeout must cover getting the "
            "connection too, not only the query."
        )
    finally:
        for conn in held:
            await conn.close()
    r, _ = await readyz(app)
    assert r.status_code == 200, "the pool is free again: readiness must check again, not remember"


async def test_failed_checks_leave_no_connection_checked_out(running, black_hole_url: str) -> None:
    app = await running(black_hole_url, readiness_timeout=0.2)
    for _ in range(3):
        assert (await readyz(app))[0].status_code == 503
    assert app.engine.sync_engine.pool.checkedout() == 0, "a failed check kept a connection"


async def test_draining_is_503_without_asking_the_database(running, db_url: str) -> None:
    app = await running(db_url)
    assert (await readyz(app))[0].status_code == 200
    app.app.state.lifecycle.draining = True
    with QueryCounter(app.engine) as q:
        r, _ = await readyz(app)
    assert r.status_code == 503, "after SIGTERM (draining) readiness must answer 503"
    assert r.json() == {"status": "not ready", "reason": "draining"}
    assert r.headers.get("cache-control") == "no-store"
    assert q.connects == 0, "while draining, answer 503 at once: no database check"
    live = await app.client.get("/healthz")
    assert live.status_code == 200, "liveness stays 200 while draining"
