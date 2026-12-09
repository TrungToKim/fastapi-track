"""GET /healthz: the process answers. Nothing else."""

import asyncio
import time

from conftest import API_KEY, QueryCounter, closed_port_url


async def test_healthz_answers_ok_without_a_key(running, db_url: str) -> None:
    app = await running(db_url)
    r = await app.client.get("/healthz")
    assert r.status_code == 200, (
        f"/healthz answered {r.status_code}. The platform's probe sends no API key: keep the key "
        "check on the /v1 routes only."
    )
    assert r.json() == {"status": "ok"}
    assert r.headers.get("cache-control") == "no-store"


async def test_business_routes_still_need_the_key(running, db_url: str) -> None:
    app = await running(db_url)
    assert (await app.client.get("/v1/events")).status_code == 401
    r = await app.client.get("/v1/events", headers={"X-API-Key": API_KEY})
    assert r.status_code == 200


async def test_healthz_never_touches_the_database(running, db_url: str) -> None:
    app = await running(db_url)
    with QueryCounter(app.engine) as q:
        for _ in range(3):
            assert (await app.client.get("/healthz")).status_code == 200
    assert q.connects == 0 and q.statements == [], (
        f"/healthz used the database ({q.connects} checkouts, statements {q.statements}). "
        "If liveness checks the database, a database outage restarts every instance."
    )


async def test_healthz_is_200_while_the_database_is_down(running) -> None:
    app = await running(closed_port_url())
    r = await app.client.get("/healthz")
    assert r.status_code == 200, "a database outage is not a reason to restart the process"


async def test_healthz_is_fast_while_the_database_hangs(running, black_hole_url: str) -> None:
    app = await running(black_hole_url)
    started = time.monotonic()
    r = await asyncio.wait_for(app.client.get("/healthz"), 5)
    assert r.status_code == 200
    assert time.monotonic() - started < 0.5
