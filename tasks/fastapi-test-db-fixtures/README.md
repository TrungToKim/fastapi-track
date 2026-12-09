# Task: fastapi-test-db-fixtures

Write the test fixtures for the Tickets API: a PostgreSQL database for each test run, built by the Alembic
migrations, and a transaction per test that is rolled back, shared by the test and the app.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). Your fixtures create their
own database on that server and drop it at the end; your `devtrail` database is never touched.

## What you get

The app is finished and correct: `app/` (FastAPI, async SQLAlchemy), `migrations/` (Alembic, one revision:
`0001_initial`) and `alembic.ini`. Don't change them; the grader checks they are as given.

| File | What to read |
|---|---|
| `app/main.py` | `create_app(settings)`: the lifespan creates the engine and keeps it on `app.state.engine` |
| `app/deps.py` | `get_session`, the dependency your override replaces |
| `app/core/config.py` | `Settings` (needs `jwt_secret`) and `DEFAULT_DATABASE_URL` |
| `migrations/env.py` | takes the URL from `config.attributes["database_url"]` (or an open connection from `config.attributes["connection"]`) |
| `tests/test_smoke.py` | example tests that use your fixtures |

## What to write: `tests/conftest.py`

| Fixture | Scope | Contract |
|---|---|---|
| `db_url` | session | Creates a **new** database (`devtrail_test_<random>`) on the server in `DATABASE_URL` (environment or `.env`; default: the Compose service), runs `alembic upgrade head` into it with Alembic's Python API (`command.upgrade`; the grader watches the SQL, so a CLI call needs a Python subprocess that inherits the environment), yields its URL (`postgresql+asyncpg://...`), and drops it at the end, also when tests fail. |
| `engine` | session | One `AsyncEngine` on `db_url`, disposed at the end. |
| `db_session` | function | An `AsyncSession` for the test, on a connection inside an outer transaction that is rolled back after the test. |
| `app` | function | `create_app(Settings(database_url=db_url, jwt_secret=...))` with its **lifespan running**, and `app.dependency_overrides[get_session]` giving every request a new session on the test's connection. Clear the overrides afterwards. |
| `client` | function | An `httpx.AsyncClient` for `app` through `ASGITransport` (`base_url="http://test"`). |

You may add more fixtures (`connection`, `settings`, ...) and helper modules in `tests/`.

The grader runs your fixtures from a temporary copy of the task, so find files from the conftest's own location
(`Path(__file__).resolve().parents[1] / "alembic.ini"`, as the starter does), never from the current folder, and
read the server URL from `DATABASE_URL` (environment or `.env`).

## The rules the grader checks

The grader copies your `tests/conftest.py` (and your helper modules, not your test files) next to its own probe
tests (`grader/probe_*.py`) and runs them:

1. **A separate PostgreSQL database.** `db_session` talks to PostgreSQL, to the database `db_url` names, which is
   not the one in `DATABASE_URL`. It no longer exists after the run.
2. **Built by the migrations.** `alembic_version` holds `0001_initial`, and the scripts in `migrations/versions/`
   created the tables the app writes to. Tables from `Base.metadata.create_all()` don't count, also not with
   `alembic stamp head`: the tests must run on the schema production gets.
3. **The lifespan runs on the test database.** `app.state.engine` exists and points at the test database.
4. **The test and the app share one transaction.** The app sees a user the test only flushed; the test sees what
   a request committed.
5. **An app rollback keeps the test's data.** After a 409 (the app rolls back), the rows the test set up are still
   there and the next request works. Hint: `join_transaction_mode`.
6. **Nothing is committed, nothing survives.** A separate connection sees empty tables while a test runs, and the
   next test starts from empty tables.
7. **No connection is left behind.** After the tests, no other connection to the test database is still in a
   transaction, and none leaked from each test (a session-scoped engine may keep a couple idle in its pool).

This task is about **rollback per test**. Truncating tables after each test is the other strategy, for
concurrency tests; you'll use it next to this one in `fastapi-testing-project`.

## Async fixtures and the event loop

An asyncpg connection belongs to the event loop that opened it. Make every async fixture
`@pytest_asyncio.fixture(loop_scope="session")` (the session ones also `scope="session"`) and put every async
test in the session loop with this hook (from pytest-asyncio's docs):

```python
from pytest_asyncio import is_async_test


def pytest_collection_modifyitems(items):
    session_loop = pytest.mark.asyncio(loop_scope="session")
    for item in items:
        if is_async_test(item):
            item.add_marker(session_loop, append=False)
```

## Check your work

```
docker compose up -d --wait
uv run task fastapi-test-db-fixtures
uv run ruff check tasks/fastapi-test-db-fixtures
```

A failing probe prints its own explanation. `test_smoke.py` failing too usually points at the same fixture.
