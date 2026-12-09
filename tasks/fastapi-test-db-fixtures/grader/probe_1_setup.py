"""Probes: a separate PostgreSQL database, built by the migrations, and the app's lifespan."""

import os

from sqlalchemy import text
from sqlalchemy.engine import make_url
from tests.probe_helpers import record

from app.deps import get_session


async def test_the_database_is_a_separate_postgresql_database(db_url, db_session) -> None:
    """db_url names a new PostgreSQL database (not the one in DATABASE_URL); db_session uses it."""
    assert db_session.bind.dialect.name == "postgresql", (
        f"db_session talks to {db_session.bind.dialect.name}, not PostgreSQL"
    )
    name = await db_session.scalar(text("SELECT current_database()"))
    record(database=name)
    assert name == make_url(db_url).database, (
        f"db_session is connected to {name!r}, but db_url names {make_url(db_url).database!r}"
    )
    server_db = make_url(os.environ["DATABASE_URL"]).database
    assert name != server_db, (
        f"The tests use {name!r}, the database in DATABASE_URL. Create a new database for the run."
    )


async def test_the_migrations_built_the_schema(db_session) -> None:
    """Alembic ran: alembic_version holds the head revision, 0001_initial."""
    exists = await db_session.scalar(text("SELECT to_regclass('alembic_version') IS NOT NULL"))
    assert exists, (
        "No alembic_version table: the schema didn't come from the migrations "
        "(`command.upgrade(cfg, 'head')`)."
    )
    version = await db_session.scalar(text("SELECT version_num FROM alembic_version"))
    assert version == "0001_initial", f"alembic_version is {version!r}, not the head 0001_initial"


async def test_the_app_runs_its_lifespan_on_the_test_database(app, db_session) -> None:
    """The lifespan ran (app.state.engine exists) with Settings that point at the test database,
    and get_session is overridden."""
    engine = getattr(app.state, "engine", None)
    assert engine is not None, (
        "app.state.engine is missing: the lifespan didn't run. ASGITransport doesn't run it; use "
        "`async with app.router.lifespan_context(app):`."
    )
    name = await db_session.scalar(text("SELECT current_database()"))
    assert engine.url.database == name, (
        f"The app's engine points at {engine.url.database!r}, not the test database {name!r}: "
        "pass Settings(database_url=db_url, ...) to create_app()."
    )
    assert get_session in app.dependency_overrides, "app.dependency_overrides has no get_session"
