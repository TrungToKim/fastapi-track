# Task: fastapi-ticketing-m1-foundation

Ticketly, milestone 1 of the final project: the foundation every later milestone stands on. Configuration that is
checked when the app starts, health checks that a platform can trust, errors as problem details, request logs
without secrets, and a CI workflow.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests create their own
database (`devtrail_test_<random>`), run the Alembic migrations on it (none yet in this milestone), and drop it at the
end. Two tests start the real server with `python -m app` on a free port.

## What you get

- `app/main.py`: `create_app(settings)` with a lifespan that keeps the engine on `app.state.engine` (the tests look
  for it there) and the session factory on `app.state.sessionmaker`.
- `app/core/config.py`: the `Settings` class (pydantic-settings), not yet checked.
- `app/core/errors.py`: the error classes (`NotFoundError`, `ConflictError`, `RuleError`, `AuthError`, ...) and
  `problem(...)`, which builds a problem details response. The handlers are yours.
- `app/core/db.py`, `app/core/logging.py`, `app/routers/health.py`, `app/__main__.py`: **your files**.
- `alembic.ini`, `migrations/env.py`: Alembic, set up. Milestone 2 writes the first revision.
- `app/models.py`: the declarative `Base` with a naming convention. No tables yet.

## Build

1. **Configuration** (`app/core/config.py`, `app/__main__.py`). Settings come from the environment (or `.env`):
   `DATABASE_URL` (required, `postgresql+asyncpg://...`), `JWT_SECRET` (required, at least 32 characters),
   `HOST`, `PORT` (1 to 65535), `LOG_LEVEL`, `READY_TIMEOUT_SECONDS` (more than 0, at most 30).
   `python -m app` checks them before anything listens. A bad value prints one line per bad setting, named as its
   environment variable, and exits with a non-zero status: no traceback, and never the value (pydantic's
   `ValidationError` text includes `input_value=...`, and one value is a secret). Good settings start Uvicorn on
   `HOST:PORT`; SIGTERM stops it.
2. **Health checks** (`app/routers/health.py`, `app/core/db.py`, the lifespan).
   - `GET /healthz`: 200 `{"status": "ok"}`. The process only: it never touches the database.
   - `GET /readyz`: 200 `{"status": "ready"}` when `SELECT 1` answers within `READY_TIMEOUT_SECONDS`, else a 503
     problem. Bound the whole check with the timeout: a database that accepts the connection and never answers
     must not hang it. Before the lifespan has started and from the first moment of its shutdown, it is 503 too.
     The 503 says nothing about the database's address or error.
3. **Problem details** (`app/core/errors.py`, registered in `create_app`). Every error is RFC 9457 problem details
   with `Content-Type: application/problem+json`: `type`, `title`, `status`, `detail`. The `type` is always
   `https://ticketly.example/problems/<slug>`, with a slug from Ticketly's list, never `about:blank`, so a client can
   branch on it: an unknown route is 404 `not-found`, a wrong method 405 `method-not-allowed`, an `HTTPException`
   keeps its status and detail (its slug comes from `HTTP_SLUGS`), an `AppError` its status, slug and detail, and
   `/readyz`'s 503 is `not-ready`. A request that fails validation is **400** `validation` (Ticketly's contract,
   shared with the Express version; FastAPI's default is 422) and adds `errors`, one item per field, never the input
   value; an id in the path that can't be parsed is a 404 `not-found` instead (ids are opaque to clients). Anything
   unexpected is a 500 `server-error` with a generic detail: the traceback goes to the server log, never to the
   client.
4. **Request logs** (`app/core/logging.py`). One record per request through Python's `logging` (records must reach
   the root logger), whose message is a JSON object with `method`, `path` (no query string), `status` and
   `durationMs`. A request that raises is logged with status 500. Never log headers, cookies, query strings or
   bodies. `configure_logging` makes the real server print every record as one JSON line on stdout.
5. **CI** (`.github/workflows/ci.yml` in this folder). One workflow on `push` and `pull_request` with a job that has
   a `postgres:<version>` service (with a health check) and runs: `uv sync --locked` (or `--frozen`),
   `ruff check`, `ruff format --check`, `mypy` and the tests, with `DATABASE_URL` pointing at the service
   (`127.0.0.1` and the published port, or the service name if the job runs in a container). Pin every action to a
   version, and let every check fail the job: no `|| true`, `continue-on-error` or `if:` on the job or a check
   step. GitHub only runs workflows from the repo root's `.github/workflows/`: copy the file there to turn it on
   (the tests read the one in this folder).

## Check your work

```
docker compose up -d --wait
uv run task fastapi-ticketing-m1-foundation
uv run ruff check tasks/fastapi-ticketing-m1-foundation
uv run mypy tasks/fastapi-ticketing-m1-foundation/app
```

Run the app yourself: put `DATABASE_URL` and a `JWT_SECRET` of 32+ characters in `.env`, then
`cd tasks/fastapi-ticketing-m1-foundation && uv run python -m app`, and open `http://127.0.0.1:8000/readyz`.

Each milestone of Ticketly is its own task folder, and each starts from the reference solution of the one before.
You may instead carry on in your own code: copy your `app/` into the next milestone's folder, keeping that folder's
tests, `conftest.py` and the files its README says you get.
