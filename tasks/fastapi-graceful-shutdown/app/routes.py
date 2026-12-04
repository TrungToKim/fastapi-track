"""Health checks and one slow endpoint. You don't need to change this file.

- `/healthz` (liveness) never touches the database and stays 200 during a shutdown.
- `/readyz` (readiness) answers 503 as soon as `app.state.lifecycle.draining` is True, else it runs
  `SELECT 1` with a timeout.
- `/work?seconds=2` holds a database connection for that long (`pg_sleep`): a stand-in for a slow
  request that must still finish when the container is stopped.
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session

router = APIRouter()
NO_STORE = {"Cache-Control": "no-store"}


@router.get("/healthz")
async def healthz() -> Response:
    return JSONResponse({"status": "ok"}, headers=NO_STORE)


@router.get("/readyz")
async def readyz(request: Request) -> Response:
    if request.app.state.lifecycle.draining:
        body = {"status": "not ready", "reason": "draining"}
        return JSONResponse(body, status_code=503, headers=NO_STORE)
    try:
        async with asyncio.timeout(1.0):
            async with request.app.state.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
    except Exception:
        body = {"status": "not ready", "reason": "database"}
        return JSONResponse(body, status_code=503, headers=NO_STORE)
    return JSONResponse({"status": "ready"}, headers=NO_STORE)


@router.get("/work")
async def work(
    session: Annotated[AsyncSession, Depends(get_session)],
    seconds: Annotated[float, Query(ge=0, le=60)] = 1.0,
) -> dict[str, float]:
    await session.execute(text("SELECT pg_sleep(:s)"), {"s": seconds})
    return {"slept": seconds}
