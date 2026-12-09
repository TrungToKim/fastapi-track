"""Health checks (as in the fastapi-health-checks task).

TODO 2: `GET /healthz`: 200 `{"status": "ok"}`, nothing outside the process.

TODO 3: `GET /readyz`, checked on every call:
- `request.app.state.lifecycle.draining`: 503 `{"status": "not ready", "reason": "draining"}`;
- else `SELECT 1` on a connection from `request.app.state.engine`, the whole check within
  `request.app.state.settings.readiness_timeout` seconds;
- 200 `{"status": "ready"}`, or 503 `{"status": "not ready", "reason": "database"}` (the error goes
  to the log, never into the response).
Both answers carry `Cache-Control: no-store`.
"""

from fastapi import APIRouter

router = APIRouter()
