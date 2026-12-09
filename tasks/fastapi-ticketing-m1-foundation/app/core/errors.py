"""Errors as RFC 9457 problem details (`application/problem+json`).

Raise an `AppError` subclass anywhere; the handlers turn it, FastAPI's own errors and any
unexpected exception into a problem: `{"type", "title", "status", "detail"}`, plus `errors` for a
request that fails validation. A response never carries a stack trace or an exception's message.

Every type is `PROBLEM_BASE + <slug>`, with a slug from Ticketly's list (never `about:blank`), so a
client can branch on the type alone.
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse

PROBLEM_JSON = "application/problem+json"
PROBLEM_BASE = "https://ticketly.example/problems/"

# The slugs of the errors that Starlette and FastAPI raise themselves (unknown routes, wrong
# methods, a body that can't be parsed) and of the catch-all handler.
HTTP_SLUGS = {
    400: "validation",
    401: "unauthenticated",
    403: "forbidden",
    404: "not-found",
    405: "method-not-allowed",
    413: "too-large",
    415: "unsupported-image",
    429: "too-many-requests",
}
SERVER_ERROR = "server-error"

logger = logging.getLogger("ticketly.errors")


class AppError(Exception):
    """A problem the client can act on. Subclasses set the status and the title; the slug is the
    subclass's own, or the one passed in (a 409 says which state forbids the action)."""

    status = 400
    slug = ""
    title = "Bad request"

    def __init__(
        self,
        detail: str,
        *,
        slug: str | None = None,
        title: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.slug = slug or self.slug
        if not self.slug:
            raise TypeError(f"{type(self).__name__} needs a slug: every problem names its type")
        self.title = title or self.title
        self.headers = headers


class NotFoundError(AppError):
    status = 404
    slug = "not-found"
    title = "Not found"


class ConflictError(AppError):
    """409: it exists, but its state forbids this (a seat is taken, an email is used). The slug
    names the state: `seats-taken`, `email-taken`, ..."""

    status = 409
    title = "Conflict"


class RuleError(AppError):
    """422: the request is well-formed but the domain rejects it (`seat-not-in-event`, ...)."""

    status = 422
    title = "Business rule broken"


class AuthError(AppError):
    """401: we don't know who this is."""

    status = 401
    slug = "unauthenticated"
    title = "Not authenticated"

    def __init__(self, detail: str, **kwargs: Any) -> None:
        kwargs.setdefault("headers", {"WWW-Authenticate": "Bearer"})
        super().__init__(detail, **kwargs)


class ForbiddenError(AppError):
    """403: we know who this is, and they may not do this."""

    status = 403
    slug = "forbidden"
    title = "Forbidden"


class TooManyRequestsError(AppError):
    status = 429
    slug = "too-many-requests"
    title = "Too many requests"


def problem(
    status: int,
    detail: str,
    *,
    slug: str,
    title: str | None = None,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> JSONResponse:
    """A problem details response of type `PROBLEM_BASE + slug`. `extra` adds members, such as
    `errors`."""
    body = {
        "type": PROBLEM_BASE + slug,
        "title": title or HTTPStatus(status).phrase,
        "status": status,
        "detail": detail,
        **extra,
    }
    return JSONResponse(body, status_code=status, headers=headers, media_type=PROBLEM_JSON)


def register_error_handlers(app: FastAPI) -> None:
    """TODO: add exception handlers (app.add_exception_handler) that answer with `problem(...)`:

    - AppError: its status, slug, title, detail and headers;
    - Starlette's HTTPException (fastapi raises it for unknown routes and wrong methods, and routes
      may raise it): its status and detail (a string), its headers, and the slug for its status
      from HTTP_SLUGS (SERVER_ERROR for a 5xx that isn't listed);
    - RequestValidationError: 400 `validation` (Ticketly's contract, not FastAPI's default 422),
      with `errors`: one item per error, naming the field and the message, never the input value.
      One exception: an error in the path (an id that can't be parsed) is a 404 `not-found`,
      because ids are opaque to clients;
    - any other Exception: 500 SERVER_ERROR, a generic detail; log the traceback on the server.
    """
