"""Health checks for the platform that runs the app.

- `/healthz` (liveness): is the process alive? It touches nothing else, so a slow database never
  gets a healthy process restarted.
- `/readyz` (readiness): should this instance get traffic? Only while the app is started, not
  shutting down, and the database answers in time.
"""

from fastapi import APIRouter, Request

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", response_model=None)
async def readyz(request: Request):
    """TODO: 200 {"status": "ready"} while the app is started (see main.py's lifespan) and
    `database_ready(...)` says yes within `settings.ready_timeout_seconds`; otherwise a 503 problem
    (`problem(503, ..., slug="not-ready")` from app.core.errors) that says nothing about the
    database's address or error. Before the lifespan has started and after its shutdown has
    begun, it is 503 too."""
    raise NotImplementedError
