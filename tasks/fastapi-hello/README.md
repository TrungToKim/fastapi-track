# Task: fastapi-hello

Set up your fastapi-track repo and make your first task pass. The FastAPI app is already written: your job is to
add a health check endpoint to it.

Needs Docker: no

## Before you start

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if you don't have it. Check with
   `uv --version`.
2. Run `uv sync` once in this repo. It installs Python 3.12 or newer (if you don't have it yet), FastAPI, pytest and
   the other tools every task uses into `.venv`.
3. Turn on the test check before each push: `git config core.hooksPath .githooks`.

## What to do

Open `app/main.py`. It creates the app with `app = FastAPI(...)` and already has one endpoint, `GET /`.

Add a health check: the small endpoint that load balancers, Docker and Kubernetes call to ask "is this service up?".

- `GET /health` answers `200` with the JSON body `{"status": "ok"}`.
- Write it with `async def`: it doesn't wait for anything yet, but later health checks will (for example a database
  ping).
- Only `GET` is allowed: FastAPI answers other methods, such as `POST /health`, with `405 Method Not Allowed` by itself.
- Keep `GET /` as it is.

The tests in `test_health.py` send real HTTP requests to the app in memory with httpx (no server needed).

## Check your work

```
uv run task fastapi-hello
```

When every test passes, commit and push your branch. To try the app in a browser, run
`uv run uvicorn app.main:app --reload --app-dir tasks/fastapi-hello` and open http://127.0.0.1:8000/docs.
