"""Structured logs: one JSON line per request, and JSON output for the real server.

The request log has the method, the path (without the query string), the status and the duration.
It never has headers, cookies, query strings or bodies: they carry tokens, codes and passwords.
"""

import logging

from starlette.types import ASGIApp, Receive, Scope, Send

access_logger = logging.getLogger("ticketly.access")


class RequestLogMiddleware:
    """Pure ASGI middleware, so it also sees the 500 of an unhandled error.

    TODO: for each HTTP request, log one record through `access_logger.info(...)` whose message is
    a JSON object: {"method", "path", "status", "durationMs"}. Take the status from the
    "http.response.start" message the app sends (wrap `send`); if the app raises before answering,
    log 500 (and let the exception go on). `scope["path"]` has no query string.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


def configure_logging(level: str) -> None:
    """For the real server only (`python -m app`). Tests capture records through `logging`.

    TODO: send every record to stdout, one JSON object per line, at `level`. The request records'
    JSON message should end up as top-level keys of the line (so `path` and `status` are keys).
    """
