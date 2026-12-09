"""Health checks.

TODO 1: `GET /healthz` (liveness): 200 `{"status": "ok"}`. It checks nothing outside the process:
no database, no other service.

TODO 2: `GET /readyz` (readiness), checked again on every call:
- `request.app.state.lifecycle.draining` is True: 503
  `{"status": "not ready", "reason": "draining"}`, without touching the database;
- else get a connection from `request.app.state.engine` and run `SELECT 1`. The whole check
  (waiting for a connection included) must finish within
  `request.app.state.settings.readiness_timeout` seconds (`asyncio.timeout`);
- it worked: 200 `{"status": "ready"}`;
- it failed or timed out: 503 `{"status": "not ready", "reason": "database"}`. Log the error; never
  put it in the response (it can name hosts, users and the connection string).

Both answers carry `Cache-Control: no-store`.
"""

from fastapi import APIRouter

router = APIRouter()
