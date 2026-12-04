"""The engine lives in the lifespan, every request gets its own session, and every connection goes
back.
"""

import asyncio
import gc

from conftest import VENUE, app_engine, fetch, make_app, make_event, make_venue
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlalchemy.orm import Session


async def test_lifespan_keeps_engine_and_sessionmaker_on_app_state(api, db_url: str) -> None:
    engine = app_engine(api)
    assert make_url(str(engine.url)).database == make_url(db_url).database, (
        "Create the engine from settings.database_url"
    )
    assert isinstance(getattr(api.state, "sessionmaker", None), async_sessionmaker), (
        "Keep the async_sessionmaker on app.state.sessionmaker"
    )


async def test_core_db_builds_a_working_engine_and_sessionmaker(db_url: str) -> None:
    from app.core.db import make_engine, make_sessionmaker
    from app.models import Venue

    engine = make_engine(db_url)
    assert isinstance(engine, AsyncEngine), (
        "make_engine returns an AsyncEngine (create_async_engine)"
    )
    try:
        factory = make_sessionmaker(engine)
        async with factory() as session:
            venue = Venue(**VENUE)
            session.add(venue)
            await session.commit()
            try:
                name = venue.name  # no reload after commit: the value is still in memory
            except Exception as e:  # MissingGreenlet with expire_on_commit=True
                raise AssertionError(
                    f"Reading venue.name after commit() failed ({type(e).__name__}). With the "
                    "default "
                    "expire_on_commit=True, the next access reloads the row: lazy IO, which async "
                    "can't do."
                ) from e
            assert name == "Blue Hall"
    finally:
        await engine.dispose()


async def test_every_request_gives_its_connection_back(api, client: AsyncClient) -> None:
    engine = app_engine(api)
    venue_id = await make_venue(client)
    event_id = await make_event(client, venue_id)
    requests = [
        ("GET", "/venues", None),
        ("GET", "/events", None),
        ("GET", f"/events/{event_id}", None),
        ("GET", "/events/999", None),  # 404 raised by your service
        ("POST", "/venues", VENUE),  # 409
        (
            "POST",
            f"/events/{event_id}/bookings",
            {"labels": ["A1", "Z9"], "customer": "asha"},
        ),  # 404
    ]
    # With the garbage collector off, a session that was never closed keeps its connection checked
    # out. (With it on, Python may clean it up later, with a warning, at a random moment.)
    gc.disable()
    try:
        for method, url, body in requests:
            r = await client.request(method, url, json=body)
            assert r.status_code < 500, f"{method} {url}: {r.status_code} {r.text}"
            out = engine.pool.checkedout()
            assert out == 0, (
                f"After {method} {url} ({r.status_code}) {out} connection(s) are still checked "
                "out. "
                "Close the session when the request ends: `async with sessionmaker() as session: "
                "yield session`."
            )
    finally:
        gc.enable()


async def test_each_request_gets_its_own_session(api, client: AsyncClient) -> None:
    venue_id = await make_venue(client)
    await make_event(client, venue_id)
    sessions: list[object] = []  # keeps them alive, so no two share an id()

    def on_begin(session, transaction, connection) -> None:
        if session not in sessions:
            sessions.append(session)

    event.listen(Session, "after_begin", on_begin)
    try:
        results = await asyncio.gather(*(client.get("/events") for _ in range(10)))
    finally:
        event.remove(Session, "after_begin", on_begin)
    assert [r.status_code for r in results] == [200] * 10, [
        r.text for r in results if r.status_code != 200
    ]
    used = len({id(s) for s in sessions})
    assert used == 10, (
        f"10 requests used {used} session(s).An AsyncSession is not safe to share between "
        "requests: give each request a new one."
    )


async def test_shutdown_closes_every_connection(db_url: str) -> None:
    app = make_app(db_url)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            await make_venue(c)
            # Several requests at once open several pooled connections.
            await asyncio.gather(*(c.get("/venues") for _ in range(5)))
        assert app_engine(app).pool.checkedin() > 0, "The pool should hold idle connections now"
    query = (
        "SELECT count(*) AS n FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid()"
    )
    left = -1
    for _ in range(20):  # the server needs a moment to end a closed connection
        left = (await fetch(db_url, query))[0]["n"]
        if left == 0:
            break
        await asyncio.sleep(0.1)
    assert left == 0, (
        f"{left} connection(s) to the database are still open after shutdown. "
        "Dispose of the engine at the end of the lifespan: `await engine.dispose()`."
    )
