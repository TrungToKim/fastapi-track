"""Health checks for the platform that runs the app.

- `/healthz` (liveness): is the process alive? It touches nothing else, so a slow database never
  gets a healthy process restarted.
- `/readyz` (readiness): should this instance get traffic? Only while the app is started, not
  shutting down, and the database answers in time.
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.db import database_ready
from app.core.errors import problem

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", response_model=None)
async def readyz(request: Request) -> JSONResponse | dict[str, str]:
    state = request.app.state
    if not getattr(state, "ready", False):
        return problem(503, "The app is starting or shutting down", slug="not-ready")
    if not await database_ready(state.engine, state.settings.ready_timeout_seconds):
        return problem(503, "The database is not reachable", slug="not-ready")
    return {"status": "ready"}
