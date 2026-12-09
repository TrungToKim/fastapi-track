# Task: fastapi-graceful-shutdown

Make the Tickets API stop the way a container should. Every deploy, scale-down and `docker compose down` sends
the process **SIGTERM**, waits a grace period (10 s for Docker and Compose by default), then sends **SIGKILL**. In that
time the app must stop getting new traffic, finish the requests it is serving, close its database connections, and
exit.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests create their own
database (`devtrail_test_<random>`) and drop it at the end. Each test starts your app as a **real process**
(`python launcher.py`, which calls `app.server.main()`), sends it SIGTERM, and watches it. Windows has no SIGTERM, so
the shutdown tests are skipped there and one test fails on purpose; run the task on macOS, Linux or WSL.

## What Uvicorn already does, and what it doesn't

Uvicorn (0.54, the version in this repo) installs its own SIGTERM handler. On SIGTERM it:

1. stops accepting new connections at once;
2. waits for the requests in flight, **forever** unless you set `timeout_graceful_shutdown`, then cancels them;
3. runs your lifespan's shutdown (the code after `yield`);
4. re-raises SIGTERM, so the process ends "killed by SIGTERM" (exit status 143 in a shell). That is a clean stop.

What it doesn't do is give the load balancer time to notice. A load balancer probes every few seconds; until it
sees readiness fail, it keeps sending requests, and they are refused.

## What you get

- `app/config.py`: `DATABASE_URL`, `HOST`, `PORT`, `DRAIN_SECONDS` (default 2) and `SHUTDOWN_TIMEOUT` (default 5).
- `app/routes.py`: `/healthz`, `/readyz` (503 `draining` when `app.state.lifecycle.draining` is True) and
  `/work?seconds=2`, which holds a database connection that long (`pg_sleep`).
- `app/db.py`: the engine, the session factory and the session dependency.
- `launcher.py` (test helper): records every `engine.dispose()` call in a file.

## What to write

1. **`app/lifecycle.py`, `install_sigterm_handler(lifecycle, drain_seconds)`**: put your handler in front of
   Uvicorn's.
   - Find Uvicorn's handler first: `signal.getsignal(signal.SIGTERM)` (Uvicorn installs it before your lifespan runs).
   - Register yours with `asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, ...)`: the callback then runs
     inside the event loop, between two pieces of your code, never in the middle of one.
   - On SIGTERM: `lifecycle.draining = True` (readiness answers 503), keep serving, and after `drain_seconds`
     (`loop.call_later`) call Uvicorn's handler with `(signal.SIGTERM, None)`.
   - A second SIGTERM while draining: call Uvicorn's handler at once.
   - Return a function that removes your handler (`loop.remove_signal_handler`) and puts Uvicorn's back
     (`signal.signal`).
2. **`app/main.py`, the lifespan**: install the handler on startup; on shutdown, remove it and
   `await engine.dispose()`, in a `finally`.
3. **`app/server.py`**: pass `timeout_graceful_shutdown=settings.shutdown_timeout` to `uvicorn.run`. One process, no
   `workers=`: scale with more containers.

The whole stop then fits a budget: `DRAIN_SECONDS + SHUTDOWN_TIMEOUT` plus a second or two must be less than the
platform's grace period (Compose: `stop_grace_period`, 10 s by default).

## The rules the tests check

The tests run with `DRAIN_SECONDS=1` and `SHUTDOWN_TIMEOUT=3`.

- Right after SIGTERM, a new connection still works: `/readyz` answers 503 `draining`, `/healthz` 200.
- The process doesn't exit before the drain is over, and exits soon after it when nothing is running.
- A request in flight at SIGTERM (2.5 s) finishes with 200. Once the drain is over, new connections are refused.
- A stuck request (30 s) is cancelled at the deadline: the process exits after about 1 + 3 s, never later than 6.5 s. With
  `SHUTDOWN_TIMEOUT=1` it exits after about 1 + 1 s: the timeout comes from the settings.
- With `DRAIN_SECONDS=8` the process still serves (readiness 503) 1.6 s after SIGTERM: the drain comes from the
  settings too.
- The engine is disposed exactly once, after the last request (no connection checked out), also after a cancel.
- A second SIGTERM during the drain stops the process at once.
- The process ends with exit code 0 or by SIGTERM (Uvicorn's re-raise), never with an error or SIGKILL.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-graceful-shutdown
uv run ruff check tasks/fastapi-graceful-shutdown
```

To watch it yourself: `DRAIN_SECONDS=3 uv run python -m app.server` inside `tasks/fastapi-graceful-shutdown`, then
`kill -TERM <pid>` from another terminal while `curl localhost:8000/work?seconds=5` runs.
