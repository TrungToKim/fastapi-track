# Task: fastapi-health-checks

Give the Tickets API the two health endpoints a container platform calls: **liveness** (`/healthz`: is the process
able to answer at all?) and **readiness** (`/readyz`: should traffic come here right now?). Readiness asks the real
database, with a timeout, and says no during a shutdown.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests create their own
database (`devtrail_test_<random>`) and drop it at the end. They also use two broken databases of their own: a
closed port (connection refused) and a "black hole" that accepts the TCP connection and never answers.

## What you get

- `app/config.py`: `Settings` with `database_url`, a required `api_key` and `readiness_timeout` (seconds, default 1).
- `app/db.py`: the engine, with a deliberately small pool (2 connections, a request waits up to 30 s for one).
- `app/lifecycle.py`: `Lifecycle(draining=False)`, kept on `app.state.lifecycle`. The next task sets `draining`
  when SIGTERM arrives.
- `app/deps.py` and `app/routers/events.py`: `GET /v1/events`, which needs an `X-API-Key` header.
- `app/main.py`: `create_app(settings)`, with the engine on `app.state.engine` and the settings on
  `app.state.settings`. Run it with `uvicorn --factory app.main:create_app`.

## What to write

1. **`GET /healthz`** in `app/health.py`: 200 `{"status": "ok"}`. Nothing outside the process: no database query,
   not even a connection from the pool. If liveness checks the database, a database outage makes the platform
   restart every instance at once, and the restarts fix nothing.
2. **`GET /readyz`** in `app/health.py`, checked again on every call (never remembered):

   | Situation | Answer |
   |---|---|
   | `app.state.lifecycle.draining` is True | 503 `{"status": "not ready", "reason": "draining"}`, without touching the database |
   | `SELECT 1` worked | 200 `{"status": "ready"}` |
   | it failed, or took longer than `settings.readiness_timeout` | 503 `{"status": "not ready", "reason": "database"}` |

   The timeout covers the **whole** check: waiting for a pooled connection, connecting, and the query. Use
   `async with asyncio.timeout(...)` around `async with engine.connect() as conn: await conn.execute(text("SELECT 1"))`.
   Log the error; never put it in the response: a driver message can name the host, the user, sometimes the
   connection string.
3. Both endpoints answer with `Cache-Control: no-store`, so no cache in between ever answers for the app.
4. **`app/main.py`**: the API key is a global dependency, so the platform's probe (which sends no key) gets 401.
   Move the check to the `/v1` router only and leave the health routes open.

## The rules the tests check

- `/healthz` answers 200 without a key, with no database use, and stays 200 (and fast) while the database is
  down or hangs. `/v1/events` still needs the key.
- `/readyz` is 200 on the real database, and it really runs a query.
- Database refused: 503 with exactly the body above, and nothing about the error in the body or the headers.
- Database hangs: 503 within `readiness_timeout` (0.3 s in one test, so a fixed `1.0` fails), and not before it
  (2 s in another).
- Every pooled connection busy: 503 within the timeout (the timeout covers the wait for a connection). When the
  connections come back, the next call is 200 again.
- Failed checks leave no connection checked out of the pool.
- Draining: 503 `draining` at once, with no database use; `/healthz` stays 200.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-health-checks
uv run ruff check tasks/fastapi-health-checks
```
