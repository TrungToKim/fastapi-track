"""Milestone 1: /healthz (the process) and /readyz (the database, with a timeout)."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from conftest import assert_problem, browser, free_port, make_settings
from sqlalchemy.engine import make_url


def _app(db_url: str, **overrides: Any) -> Any:
    from app.main import create_app

    return create_app(make_settings(db_url, **overrides))


def _closed_port_url(db_url: str, password: str = "devtrail") -> str:
    """A database URL nobody listens on: connections are refused at once."""
    url = make_url(db_url).set(host="127.0.0.1", port=free_port(), password=password)
    return url.render_as_string(hide_password=False)


@asynccontextmanager
async def black_hole() -> AsyncIterator[str]:
    """A server that accepts connections and never answers: a database that hangs."""
    held: list[asyncio.StreamWriter] = []

    async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        held.append(writer)

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"postgresql+asyncpg://devtrail:devtrail@127.0.0.1:{port}/devtrail"
    finally:
        for writer in held:
            writer.close()
        server.close()


async def test_healthz_answers_ok(client) -> None:
    r = await client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}, r.text


async def test_healthz_never_touches_the_database() -> None:
    async with black_hole() as url:
        app = _app(url)
        async with app.router.lifespan_context(app), browser(app) as c:
            started = time.monotonic()
            r = await c.get("/healthz")
            elapsed = time.monotonic() - started
    assert r.status_code == 200 and r.json() == {"status": "ok"}, r.text
    assert elapsed < 1, (
        f"/healthz took {elapsed:.1f} s with a database that hangs: liveness checks only the "
        "process. A database check there gets healthy processes restarted when the database is "
        "slow."
    )


async def test_readyz_answers_ready_when_the_database_answers(client) -> None:
    r = await client.get("/readyz")
    assert r.status_code == 200 and r.json() == {"status": "ready"}, r.text


async def test_readyz_is_503_when_the_database_is_down(db_url: str) -> None:
    password = "pw-Kq7-never-shown"
    app = _app(_closed_port_url(db_url, password), ready_timeout_seconds=2)
    async with app.router.lifespan_context(app), browser(app) as c:
        started = time.monotonic()
        r = await c.get("/readyz")
        elapsed = time.monotonic() - started
    body = assert_problem(r, 503)
    assert body["type"].endswith("/not-ready"), f"a 503 from /readyz is of type not-ready: {body}"
    assert elapsed < 3, f"/readyz took {elapsed:.1f} s"
    assert password not in r.text and "postgresql" not in r.text, (
        f"/readyz must not show the database URL or the driver's error: {body}"
    )


async def test_readyz_gives_up_after_the_timeout_when_the_database_hangs() -> None:
    async with black_hole() as url:
        app = _app(url, ready_timeout_seconds=0.5)
        async with app.router.lifespan_context(app), browser(app) as c:
            started = time.monotonic()
            r = await c.get("/readyz")
            elapsed = time.monotonic() - started
            # The app still answers other requests afterwards.
            assert (await c.get("/healthz")).status_code == 200
    assert_problem(r, 503)
    assert elapsed < 2, (
        f"/readyz took {elapsed:.1f} s against a database that never answers, with "
        "READY_TIMEOUT_SECONDS=0.5. Bound the whole check (connect and query) with the timeout: "
        "asyncpg's own connect timeout is 60 s."
    )


async def test_readyz_is_503_before_startup_and_after_shutdown(db_url: str) -> None:
    app = _app(db_url)
    async with browser(app) as c:
        r = await c.get("/readyz")
        assert_problem(r, 503)
        async with app.router.lifespan_context(app):
            r = await c.get("/readyz")
            assert r.status_code == 200, r.text
        r = await c.get("/readyz")
    assert_problem(r, 503)
