# Task: fastapi-testing-project

Module 8 project: write the test suite for a finished Tickets API. Your tests are graded by **mutation**: they
must pass against the app as given, and fail against copies of it with bugs planted in them.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434).

## What you get

A correct app in `app/` with its migrations in `migrations/` (the same Tickets API as in
`fastapi-test-db-fixtures`). Don't change `app/`, `migrations/` or `alembic.ini`; the grader checks they are as
given. Everything you write goes in `tests/`: `conftest.py`, helper modules (factories) and `test_*.py` files.

## The API

Errors are `{"error": {"code", "message"}}`. Request validation errors are FastAPI's 422 with a `detail` list.

| Route | Who | Success | Failures |
|---|---|---|---|
| `POST /auth/signup` `{email, password, role}` | anyone | 201 `{id, email, role}` (email trimmed and lowercased) | 409 `email_taken`; 422 |
| `POST /auth/token` (form: `username`, `password`, optional `scope`) | anyone | 200 `{access_token, token_type, expires_in, scope}` | 401 `invalid_credentials` |
| `GET /users/me` | any valid token | 200 `{id, email, role, scopes}` | 401 |
| `POST /events` `{title, starts_at, capacity, price_cents}` | token with `events:write` | 201 event | 401, 403 `insufficient_scope`, 422 |
| `GET /events?limit=&offset=` | anyone | 200 `{items, total, limit, offset}` | 422 |
| `GET /events/{id}` | anyone | 200 event | 404 `not_found` |
| `POST /events/{id}/bookings` `{quantity}` | token with `bookings:write` | 201 `{id, event_id, user_id, quantity}` | 401, 403, 404, 409 `sold_out`, 422 |
| `GET /bookings/{id}` | token with `bookings:read` | 200 booking, **only the caller's own** | 401, 403, 404 (also for another user's booking) |

- An event is `{id, organiser_id, title, starts_at, capacity, price_cents, seats_left}`; `starts_at` comes back
  in UTC; `seats_left` is `capacity` minus the tickets booked.
- Validation: `title` 1 to 200 characters after trimming; `starts_at` with a time zone; `capacity` 1 to 10 000;
  `price_cents` 0 to 10 000 000; `quantity` 1 to 10; `limit` 1 to 100 (default 20); `offset` 0 or more.
  Events are listed by id.
- Scopes: an `organiser` may hold `events:write`; a `buyer` may hold `bookings:read` and `bookings:write`. A
  token's scopes outside its user's role count for nothing.
- Tokens: HS256 JWTs from `app.core.security.create_access_token(settings, user_id, scopes, now=..., lifetime=...)`,
  valid 15 minutes. 401 for no token, a bad or expired token, or a token for a user that doesn't exist.
- No overselling: twenty buyers racing for the last five seats get five 201s and fifteen 409s.

## How it is graded

`uv run task fastapi-testing-project` runs your tests directly, then the grader (`test_grading.py`):

1. **Your tests pass against the app as given**, on a PostgreSQL test database of their own whose schema the
   Alembic migrations built. The grader watches the SQL of the run, and fails it when SQL goes anywhere but
   PostgreSQL; when the tests use (or write to) the database in `DATABASE_URL` itself; when the tables come from
   `create_all()` (also with `alembic stamp`) instead of the scripts in `migrations/versions/`; when the app's own
   queries (the booking insert, the event row lock) never ran on the test database; or when a test reads the
   app's source files. A mocked session or SQLite won't do. Run the migrations in the test process
   (`command.upgrade`), or in a Python subprocess that inherits the environment, so the grader sees their SQL.
   Only when this run passes do the mutants run.
2. **Your tests catch every planted bug.** The grader runs your tests again against nine copies of the app, each
   with one bug, and for each at least one test must fail **in its body** (an assertion or an exception in the
   test function). Errors in fixtures, collection errors and crashes don't count:

   | Planted bug | |
   |---|---|
   | an oversell race | bookings without the row lock |
   | another oversell race | the row lock taken after the seats were counted (the SQL still has `FOR UPDATE`) |
   | a missing ownership check | BOLA on `GET /bookings/{id}` |
   | a pagination off-by-one | one item too many per page |
   | a wrong status code | sold out answers 400 instead of 409 |
   | a missing scope check | `POST /events` without `events:write` |
   | an expired token accepted | `exp` not checked |
   | a validation gap | one rule of the request schemas dropped |
   | a wrong `seats_left` | bookings not subtracted |

   A suite that only checks status codes, or asserts nothing, can't catch them all. A bug that survives is named
   in the output, with what it does.

The runs happen one at a time, so a failure can only come from the copy being tested. Each run may take 60 s
and all of them together 150 s; the grading stops at the first run that times out. The reference suite takes
about 2 s per run.

Each run uses a temporary copy of the task (`app/`, `migrations/`, `alembic.ini`, `tests/`) in its own pytest
process, with your `DATABASE_URL` in the environment. So keep everything in `tests/` and find `alembic.ini` from
`Path(__file__)`, not from the current folder.

## What your suite needs

- **The fixtures from `fastapi-test-db-fixtures`**: a test database built by the migrations, rollback per test,
  `app` and `client` with the session override. Copy your `conftest.py`.
- **A committed client for the race.** The rollback client puts every request on one connection, so it can't race.
  Add a fixture whose app keeps its own engine (no override), arrange the data with a separate session and
  `commit()`, fire the bookings together with `asyncio.gather`, and `TRUNCATE ... RESTART IDENTITY CASCADE`
  afterwards. A `concurrency` marker lets you skip it while you work (`-m "not concurrency"`).
- **Factories** for users, events and bookings, and a helper that makes tokens with `create_access_token`.
- **Exact assertions**: status codes *and* bodies, counts, error codes; two users for ownership; a fresh-token
  control next to the expired token.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-test-db-fixtures      # your fixtures, first
uv run task fastapi-testing-project
uv run ruff check tasks/fastapi-testing-project
```

While you write tests, run only yours: `uv run pytest tasks/fastapi-testing-project/tests`. Coverage:
`uv run pytest tasks/fastapi-testing-project/tests --cov=app --cov-report=term-missing`.
