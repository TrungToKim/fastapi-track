# FastAPI track

Practice tasks for the DevTrail FastAPI track, written in Python. Each task is a small folder in `tasks/`.
You need [uv](https://docs.astral.sh/uv/) and Git. uv installs Python 3.12 or newer and the dependencies for you.

Run `uv sync` once after cloning; Docker only for tasks marked Needs Docker.
Those tasks say "Needs Docker: yes" in their README: start the services with `docker compose up -d --wait` before you
test them. PostgreSQL listens on port 5434 (user, password and database `devtrail`; see `.env.example`).
Lint your code with `uv run ruff check tasks/<task-id>`; `uv run mypy tasks/<task-id>` checks the type hints.

<!-- devtrail:workflow:start -->
## How to do a task

1. Clone your copy of this repo and open the folder.
2. Run `uv sync`. It installs Python and every dependency the tasks use into `.venv`.
3. Turn on the test check before each push: `git config core.hooksPath .githooks`
   (`uv run task` also turns it on the first time you run it).
4. Make a branch for the task: `git switch -c task/<task-id>`
5. Open `tasks/<task-id>/README.md` and read what to build.
6. Write your code in `tasks/<task-id>/`.
7. Run the tests: `uv run task <task-id>` (`uv run task` runs every task)
8. Save your work: `git add -A` and `git commit -m "Solve <task-id>"`
9. Push it: `git push -u origin task/<task-id>`

DevTrail marks the task as done when it sees your push.

Before each push, the repo runs the tests for your task. If a test fails, the push stops.
If you still want to push, use `git push --no-verify`. This skips the check.
It is your choice.

The push also stops if the branch is `task/<task-id>` but your repo has no `tasks/<task-id>` folder yet.

## Get new tasks

New tasks are added to the template over time. To get them, run this on your `main` branch
(the task page shows it with the right owner and track):

```
git switch main
git pull --no-rebase --no-edit --allow-unrelated-histories -X theirs https://github.com/<owner>/<track> main
git push --no-verify origin main
```

The new tasks are not solved yet, so that one push of `main` skips the test check. Then start the new task branch
from `main`. Your repo was made from the template, so the first pull joins two
separate histories (`--allow-unrelated-histories`). Where a line differs, the template's version wins (`-X theirs`);
your `task/...` branches are not touched. Run `uv sync` again afterwards: new tasks can bring new dependencies.
<!-- devtrail:workflow:end -->

## Tasks

- `fastapi-hello`: set up the repo and add a health check endpoint to a small FastAPI app.
- `fastapi-app-settings`: move the Tickets API's config into one typed pydantic-settings class, read it through a dependency and check it when the app starts.
- `fastapi-event-images`: safe event image uploads: magic-byte checks, generated names with the checked extension, streaming to disk and a body size limit middleware.
- `fastapi-structure-project`: module 5b project: refactor a one-file Tickets API into routers, schemas, models, services, deps and core.
- `fastapi-tickets-db`: module 6: the Tickets API on PostgreSQL with async SQLAlchemy: constraints in the database, the engine in the lifespan, one session per request, eager loading without N+1, and bookings that stay all-or-nothing under concurrent requests.
- `fastapi-alembic-migrations`: module 6: autogenerate an Alembic migration from changed models, review it, and make it keep the data (split a column, backfill a NOT NULL column), with a downgrade that restores it.
- `fastapi-refresh-tokens`: module 7: rotating refresh tokens on PostgreSQL: only SHA-256 hashes stored, a reused token revokes its family, logout, and ten concurrent refreshes with one winner.
- `fastapi-oauth-scopes`: module 7: OAuth2 scopes with Security and SecurityScopes on every route of the Tickets API: logins get at most the role's scopes, a missing scope is 403 with the insufficient_scope challenge, and the current role caps every token.
- `fastapi-auth-project`: module 7 project: the Tickets API gets Argon2id sign-up and login, pinned JWT access tokens, rotating refresh tokens in an HttpOnly cookie, organiser and buyer scopes, and "Log in with ..." through OpenID Connect (PKCE, state, nonce, a verified ID token, linking by verified email only, no open redirect).
- `fastapi-test-db-fixtures`: module 8: pytest fixtures for the Tickets API on real PostgreSQL: a database per test run built by the Alembic migrations, a rolled-back transaction per test shared by the test and the app (SAVEPOINTs), and an app client with its lifespan and overrides, checked by hidden probe tests.
- `fastapi-testing-project`: module 8 project: write the test suite for a finished Tickets API, graded by mutation on PostgreSQL: it must pass on the real app and catch eight planted bugs (an oversell race, BOLA, a pagination off-by-one, a wrong status, a missing scope, an accepted expired token, a validation gap, a wrong seats_left).
- `fastapi-health-checks`: module 10: liveness and readiness for the Tickets API on PostgreSQL: /healthz never touches the database, /readyz runs SELECT 1 inside one timeout that also covers the wait for a pooled connection, answers 503 while draining, leaks no error details, and the health routes stay outside the API key.
- `fastapi-graceful-shutdown`: module 10: SIGTERM like `docker stop`, tested on a real Uvicorn process: readiness 503 and a drain in front of Uvicorn's own handler, the in-flight request finishes, a stuck one is cut at the graceful timeout, the lifespan disposes the engine, and the process exits within the deadline.
- `fastapi-docker-project`: module 10 project: a multi-stage uv Dockerfile (uv sync --locked --no-dev, slim runtime, non-root, exec-form CMD, no secrets), a .dockerignore and a compose.yaml with PostgreSQL, a one-off migrate service and the app, plus readiness and graceful shutdown in the app; the Docker files are checked by parsing.
- `fastapi-ticketing-m1-foundation`: module 12, Ticketly final project, milestone 1: validated config, /healthz and /readyz, problem-details errors, structured logs without secrets, and a CI workflow.
- `fastapi-ticketing-m2-data-model`: module 12, milestone 2: users, venues, events and seats in PostgreSQL with Alembic and database constraints, ownership and draft visibility, stable keyset pagination, and no N+1 queries.
- `fastapi-ticketing-m3-auth`: module 12, milestone 3: Argon2id sign-up and login, rotating refresh tokens with reuse detection, buyer and organiser roles, IDOR checks that answer 404, a login rate limit, and GitHub sign-in with state and PKCE.
- `fastapi-ticketing-m4-checkout`: module 12, milestone 4: all-or-nothing seat holds that never oversell under real concurrent requests, lazy expiry, and idempotent checkout with an Idempotency-Key.
- `fastapi-ticketing-m5-images`: module 12, milestone 5: event poster uploads checked by magic bytes, size-limited while streaming, stored under generated names, owner-only, and safe under concurrent uploads.
- `fastapi-ticketing-m6-ship`: module 12, milestone 6: your own test suite graded by mutation (including an oversell race only a concurrent test catches), a multi-stage Dockerfile and Compose file checked by parsing, graceful shutdown, and docs/DEPLOY.md.
- `fastapi-ticketing-m7-design-doc`: module 12, milestone 7: docs/DESIGN.md for your Ticketly, checked against your real schema and a rubric (data model, concurrency, idempotency, security, failure modes, scale).
