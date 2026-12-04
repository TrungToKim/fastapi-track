# Task: fastapi-ticketing-m6-ship

Ticketly, milestone 6: ship it. A test suite of your own that catches real bugs, a production image, a Compose file
that migrates once and then starts the app, a graceful shutdown, and the deploy and rollback steps written down.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). **The Dockerfile,
`.dockerignore` and `compose.yaml` are checked by parsing them** (as in `fastapi-docker-project`): nothing is built,
no Docker needed for that part. If you have Docker, build and run it yourself too (the last section).

## What you get

Milestone 5's reference solution, plus:

- `app/core/config.py`: `DRAIN_SECONDS` (5). `app/main.py` installs your SIGTERM handler in the lifespan.
- `pyproject.toml` and `uv.lock`: Ticketly as its own deployable project, locked (what the image installs). Don't
  change them.
- `tests/conftest.py` and `tests/__init__.py`: fixtures for your suite (a migrated test database of its own, empty
  tables per test, the app, clients, users and tokens, an event on sale).
- `grader/`: a frozen copy of the reference app (`grader/ticketly/`) and the probe the grader loads. Don't change them.
- `docker_rules.py`, `launcher.py`, `conftest.py`: test helpers. The tests in this folder don't run your `tests/`.
- **Your files:** `app/core/lifecycle.py`, `Dockerfile`, `.dockerignore`, `compose.yaml`, `docs/DEPLOY.md`, and
  `tests/test_*.py`.

The earlier milestones' tests are not in this folder: your own suite takes their place here (they stay in the m5
folder).

## 1. Your test suite, graded by mutation

Write `tests/test_*.py`. `test_m6_grading.py` runs your suite against `grader/ticketly/`, first as it is (every test
must pass, on a test database of its own built by the migrations), then against copies with one bug planted in each.
Every planted bug must make at least one of your tests fail **in its body** (a fixture error doesn't count), and the
runs happen strictly one at a time:

| Planted bug | What it breaks |
|---|---|
| `oversell-race` | holds take no row lock, and the schema's guard is a trigger that ignores other transactions' seat rows written after its own transaction began |
| `count-before-lock` | holds keep `FOR UPDATE` but check the seats before taking it (and the same trigger) |
| `bola` | `GET /orders/{id}` answers anyone's order |
| `idempotency-replay` | a retry with the same key and body is not replayed |
| `expired-hold-accepted` | checkout sells an expired hold |

Test behaviour through the API and the database, never the source: a test that reads `app/*.py` doesn't count.
The two race bugs can't be caught one request at a time. In their copies, `UNIQUE (seat_id)` on `hold_seats` is
replaced by a trigger that refuses a second row for a seat that already has one: holding a held seat again,
inserting a second `hold_seats` row with SQL, or updating a row's `seat_id` onto a held seat (in a later
transaction or in the same one) is still refused, exactly as in the correct app. But this trigger only counts rows of its own transaction and rows committed before
its transaction began, so two holds writing the same seat at the same moment both get through (even when `FOR UPDATE` makes
the second one wait). Only a real concurrent test catches them: two transactions that overlap, typically many
requests at once with `asyncio.gather`, each on its own connection, asserting one 201.
Run your suite alone with `uv run pytest tasks/fastapi-ticketing-m6-ship/tests`.

## 2. Graceful shutdown (`app/core/lifecycle.py`)

As in `fastapi-graceful-shutdown`: at the first SIGTERM, `/readyz` answers 503 at once, the app keeps serving for
`DRAIN_SECONDS`, then Uvicorn's own handler stops accepting, finishes the requests in flight (at most
`--timeout-graceful-shutdown`) and the lifespan disposes of the engine. A second SIGTERM hands over at once.

**Windows:** asyncio on native Windows has no signal handlers (`loop.add_signal_handler` raises
`NotImplementedError`), so the app's lifespan, and with it the grader's runs of your suite, can't start there. Run
this task under WSL, macOS or Linux, or in Docker.

## 3. The image (`Dockerfile`)

As in `fastapi-docker-project` (read its README for every rule): a multi-stage uv build from a pinned slim image, uv
from its pinned image, `uv sync --locked --no-dev --no-install-project` before the code, a runtime stage with the venv
and no uv, `app/`, `alembic.ini` and `migrations/` owned by root, a non-root user, no secrets, and `CMD` in exec form:

```
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "5"]
```

New here: images are user data. Set `ENV UPLOAD_DIR` to an absolute folder outside the code (for example
`/data/uploads`) and create it owned by the app user (`install -d -o app -g app /data/uploads`): the only place the app
may write. No other `chown`.

## 4. `.dockerignore` and `compose.yaml`

`.dockerignore`: as in module 10, and also the local `uploads/` and your `tests/`.

`compose.yaml`: `db`, a one-shot `migrate` (`alembic upgrade head`, the same build, `restart: "no"`) and `app`, with the
rules of module 10 (healthchecks, `depends_on` conditions, `init: true`, a `stop_grace_period` that fits the drain and
the graceful timeout). New here: `JWT_SECRET` comes from the environment (`${JWT_SECRET:?...}`), never a value in the
file; and a named volume is mounted at `UPLOAD_DIR`. YAML anchors and merge keys (`x-app: &app`, `<<: *app`) are fine.

## 5. `docs/DEPLOY.md`

Sections `## Build`, `## Configuration`, `## Deploy`, `## Migrations`, `## Rollback` and `## Verify`, each with at
least 40 words and no placeholder text. Configuration names `DATABASE_URL` and `JWT_SECRET` and where secrets live;
Migrations or Deploy name the one-shot `migrate` step and `alembic upgrade head`; Rollback says how to go back to the
previous image and what happens to the schema; Verify checks `/readyz`.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-ticketing-m6-ship
uv run pytest tasks/fastapi-ticketing-m6-ship/tests
uv run ruff check tasks/fastapi-ticketing-m6-ship
```

With Docker, from `tasks/fastapi-ticketing-m6-ship`: `JWT_SECRET=$(python -c "import secrets;
print(secrets.token_urlsafe(32))") docker compose up --build`, then `curl -i localhost:8000/readyz`, and
`docker compose stop app` to watch the drain.
