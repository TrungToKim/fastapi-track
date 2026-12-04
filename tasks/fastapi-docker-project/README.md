# Task: fastapi-docker-project

Module 10 project: make the Tickets API **deployable**. A production image built with uv, a `.dockerignore`, and a
`compose.yaml` that starts PostgreSQL, applies the migrations **once**, then starts the app. The app gets readiness and
a graceful shutdown, and stops changing the schema at startup.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434); the app tests create their own
databases (`devtrail_test_<random>`) and drop them at the end. **The Dockerfile, `.dockerignore` and `compose.yaml` are
checked by parsing them**: the tests build nothing and need no Docker for that part. If you have Docker, build and run
it yourself too (the last section).

## What you get

- `app/`: the Tickets API (`GET /events`, `POST /events`), settings from the environment (`DATABASE_URL` is required),
  the engine and sessions. `app/health.py`, `app/lifecycle.py` and `app/main.py` have TODOs.
- `alembic.ini`, `migrations/`: one migration that creates the `events` table. `alembic upgrade head` applies it.
- `pyproject.toml`, `uv.lock`: this project's own dependencies, locked (what the image installs). Don't change them.
- `Dockerfile`, `compose.yaml`: starters that work on a laptop, and that is all.
- `docker_rules.py`, `launcher.py`, `conftest.py`: test helpers.

## The app

1. **`app/health.py`**: `/healthz` and `/readyz`, as in `fastapi-health-checks`: liveness never touches the database;
   readiness runs `SELECT 1` within `settings.readiness_timeout`, answers 503 `draining` while
   `app.state.lifecycle.draining` is True, and 503 `database` when the check fails. `Cache-Control: no-store`.
2. **`app/lifecycle.py`**: the SIGTERM handler, as in `fastapi-graceful-shutdown`.
3. **`app/main.py`**: the lifespan creates the tables at startup. Remove that: the `migrate` service applies the
   migrations once per deploy. Install the SIGTERM handler with `settings.drain_seconds`; on shutdown remove it and
   dispose of the engine.

## The image (`Dockerfile`)

Rewrite it as a **multi-stage uv build**:

1. **A build stage** from a pinned slim Python image (`python:3.14-slim`; the stages must use the same Python). A
   common base stage (`FROM python:3.14-slim AS base`, then `FROM base AS build` and `FROM base AS runtime`) is fine,
   and so is an extra test stage with dev tools that the runtime doesn't copy from.
   - Get uv from its image, pinned: `COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv`.
   - Copy `pyproject.toml` and `uv.lock` **before the code**, then
     `RUN uv sync --locked --no-dev --no-install-project`. `--locked` installs exactly `uv.lock` and fails the build
     when it no longer matches `pyproject.toml` (`--frozen` skips that check; a `uv lock` in the build defeats it);
     `--no-dev` leaves pytest and ruff out, in every `uv sync` that feeds the runtime's venv.
     A cache mount (`RUN --mount=type=cache,target=/root/.cache/uv ...`) keeps downloads between builds, outside
     the image. No `pip install` anywhere.
2. **A runtime stage** from the same slim image.
   - `COPY --from=build /app/.venv /app/.venv` (any venv path works, such as `/opt/venv` with
     `UV_PROJECT_ENVIRONMENT`), and put its `bin` first on `PATH`. No uv in this stage, not even copied from the build
     stage.
   - Copy `app/`, `alembic.ini` and `migrations/`: the `migrate` service runs this same image.
   - Create a user (`RUN useradd --system --uid 10001 app`) and switch to it (`USER app`). Leave the code owned by
     root (no `--chown`, no `chown`, no `chmod` or `--chmod` that lets others write): the app can read it, not
     rewrite it.
   - `CMD` in **exec form** (a JSON array) that starts **uvicorn** itself:
     `["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "5"]`.
     Not `fastapi dev`, no `--reload`, one process (no `--workers`, no `WEB_CONCURRENCY` above 1: uvicorn reads it as
     the default `--workers`). (`fastapi run` has no graceful timeout option.)
   - A `HEALTHCHECK` is optional; if you add one, it calls `http://127.0.0.1:8000/healthz` and fails on a 503
     (Python's `urllib.request.urlopen` raises on 4xx/5xx, and `http.client` works too). The slim image has no
     curl or wget, and httpx is a dev dependency that `--no-dev` leaves out: a check that uses them fails on every run,
     so the tests reject it (curl or wget pass only if your Dockerfile installs them).
3. **No secrets in the image.** No `ENV` or `ARG` named like a secret (`*_KEY`, `*_SECRET`, `*_TOKEN`, `*PASS*`,
   `DATABASE_URL`, ...) or holding a URL with a password; no secret or password URL inside a `RUN` (or a `RUN`
   heredoc); no `.env` copied in, written by a heredoc, or created by a `RUN`. `ENV` and `ARG` values are stored in the image metadata, and `docker history` shows them to anyone who
   pulls it. Settings come at run time.

## `.dockerignore`

It decides what enters the build context, so what `COPY` can ever see. Leave out `.env` and every `.env.*` (an
`!.env.example` exception is fine), `.venv`, `.git`, and `__pycache__` at **any** depth (`**/__pycache__`). Keep
`app/`, `migrations/`, `alembic.ini`, `pyproject.toml` and `uv.lock` in.

## `compose.yaml`

Three services:

| Service | What it does | The rules |
|---|---|---|
| `db` | PostgreSQL | a pinned image, a `pg_isready` healthcheck, a named volume at `/var/lib/postgresql` (given); no published port, or only on `127.0.0.1` |
| `migrate` | `alembic upgrade head`, then exits | the same build (or image) as `app`; waits for `db: service_healthy`; `restart: "no"` |
| `app` | the API | waits for `db: service_healthy` **and** `migrate: service_completed_successfully`; `DATABASE_URL` uses the host `db`; a healthcheck on `/readyz` that fails on a 503; `init: true`; a `stop_grace_period` longer than `DRAIN_SECONDS` + the graceful timeout + 1 s (10 s by default) |

If you give `app` a `command:`, it replaces the image's `CMD`, so the same rules apply to it (uvicorn, no reload,
the graceful timeout that the grace period must fit). `depends_on` must use the long form with a `condition`: the short form (`- db`) waits for the container to start,
not for PostgreSQL to accept connections. YAML anchors and merge keys (`x-app: &app` ... `<<: *app`) are fine.

## The rules the tests check

- `test_dockerfile.py`: the rules of "The image", one test each.
- `test_dockerignore.py`: each path above is left out or kept in (Docker's matching rules).
- `test_compose.py`: the table above.
- `test_app.py`: starting the app creates no table; the `migrate` command builds the schema and can run twice; then
  the API works; `/healthz` and `/readyz` as above.
- `test_shutdown.py`: the app started with **your CMD's arguments** (host and port replaced, `DRAIN_SECONDS=1`)
  answers 503 on `/readyz` right after SIGTERM, finishes a request in flight, disposes of the engine and exits within
  the drain plus your graceful timeout. Skipped on Windows.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-docker-project
uv run ruff check tasks/fastapi-docker-project
```

With Docker, from `tasks/fastapi-docker-project`:

```
docker compose up --build        # db, then migrate (exits 0), then app
curl -i localhost:8000/readyz
docker compose stop app          # watch the drain and the shutdown in the logs
docker compose down              # add -v to delete the database volume
```

This compose project uses its own network and volume, but it publishes port 8000; stop it before running other
things on that port.
