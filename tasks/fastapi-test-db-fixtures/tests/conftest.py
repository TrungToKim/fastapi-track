"""Your fixtures for testing the Tickets API on a real PostgreSQL. Write them here.

The README describes each one. In short:

- `db_url` (session scope): create a new database on the server in DATABASE_URL, run the Alembic
  migrations into it, yield its URL, drop it at the end (also when tests fail).
- `engine` (session scope): one AsyncEngine on db_url, disposed at the end.
- `db_session`: an AsyncSession inside a transaction that is rolled back after each test.
- `app`: `create_app(Settings(...))` pointed at the test database, with its lifespan running and
  `get_session` overridden so each request gets a session on the test's connection and
  transaction.
- `client`: an httpx.AsyncClient for `app` through ASGITransport.
"""

from pathlib import Path

import pytest

TASK_DIR = Path(__file__).resolve().parents[1]  # the task folder: alembic.ini is here


@pytest.fixture(scope="session")
def db_url():
    # TODO: a new database (devtrail_test_<random>), migrated with Alembic; dropped at the end
    pytest.fail("TODO: write the db_url fixture in tests/conftest.py")


@pytest.fixture
def db_session():
    # TODO: an AsyncSession on a connection with an outer transaction, rolled back after the test
    pytest.fail("TODO: write the db_session fixture in tests/conftest.py")


@pytest.fixture
def app():
    # TODO: create_app(Settings(database_url=..., jwt_secret=...)), the lifespan running,
    # app.dependency_overrides[get_session] set; clear the overrides afterwards
    pytest.fail("TODO: write the app fixture in tests/conftest.py")


@pytest.fixture
def client():
    # TODO: httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    pytest.fail("TODO: write the client fixture in tests/conftest.py")
