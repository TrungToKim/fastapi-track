"""The app on PostgreSQL: health checks, no schema change at startup, migrations on their own."""

import asyncio
import time
from typing import Any

import pytest
from conftest import closed_port_url, fetchval, run_migrations
from test_compose import command_words, service

NOT_READY_DB = {"status": "not ready", "reason": "database"}


def migrate_argv(compose: dict[str, Any]) -> list[str]:
    words = command_words(service(compose, "migrate").get("command"))
    if not words:
        pytest.fail("the migrate service has no command", pytrace=False)
    return words


async def readyz(app, limit: float = 5.0):
    started = time.monotonic()
    try:
        r = await asyncio.wait_for(app.client.get("/readyz"), limit)
    except TimeoutError:
        pytest.fail(f"/readyz didn't answer within {limit} s: the check needs a timeout")
    return r, time.monotonic() - started


async def test_startup_leaves_the_schema_alone(running, new_db) -> None:
    url = new_db()
    await running(url)
    tables = await fetchval(url, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
    assert tables == 0, (
        f"Starting the app created {tables} table(s). With three instances, three processes "
        "would change the schema at once. Remove create_all / migrations from the lifespan: the "
        "migrate service applies them once per deploy."
    )


async def test_the_migrate_command_builds_the_schema_and_can_run_twice(
    compose, running, new_db
) -> None:
    url = new_db()
    argv = migrate_argv(compose)
    for attempt in (1, 2):
        result = run_migrations(url, argv)
        assert result.returncode == 0, (
            f"`{' '.join(argv)}` failed (run {attempt}):\n{result.stdout[-1500:]}"
            f"{result.stderr[-1500:]}"
        )
    assert await fetchval(url, "SELECT to_regclass('public.events') IS NOT NULL")
    assert await fetchval(url, "SELECT version_num FROM alembic_version") == "0001_events"

    app = await running(url)
    created = await app.client.post("/events", json={"title": "Rock Night"})
    assert created.status_code == 201, created.text
    listed = await app.client.get("/events")
    assert listed.json() == {"items": [{"id": created.json()["id"], "title": "Rock Night"}]}


async def test_healthz_never_needs_the_database(running) -> None:
    app = await running(closed_port_url())
    r = await app.client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers.get("cache-control") == "no-store"


async def test_readyz_ready_on_a_working_database(running, new_db) -> None:
    app = await running(new_db())
    r, _ = await readyz(app)
    assert r.status_code == 200 and r.json() == {"status": "ready"}, r.text
    assert r.headers.get("cache-control") == "no-store"


async def test_readyz_503_when_the_database_is_down(running) -> None:
    app = await running(closed_port_url())
    r, _ = await readyz(app)
    assert r.status_code == 503 and r.json() == NOT_READY_DB, r.text
    assert "hunter2" not in r.text + str(r.headers)


async def test_readyz_times_out_on_a_hung_database(running, black_hole_url: str) -> None:
    app = await running(black_hole_url, readiness_timeout=0.3)
    r, took = await readyz(app)
    assert r.status_code == 503 and r.json() == NOT_READY_DB
    assert took < 0.9, f"readiness_timeout is 0.3 s but /readyz took {took:.2f} s"


async def test_readyz_503_while_draining(running, new_db) -> None:
    app = await running(new_db())
    app.app.state.lifecycle.draining = True
    r, _ = await readyz(app)
    assert r.status_code == 503
    assert r.json() == {"status": "not ready", "reason": "draining"}
    assert (await app.client.get("/healthz")).status_code == 200
