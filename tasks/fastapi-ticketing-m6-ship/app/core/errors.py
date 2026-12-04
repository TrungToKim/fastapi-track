"""Errors as RFC 9457 problem details (`application/problem+json`).

Raise an `AppError` subclass anywhere; the handlers below turn it, FastAPI's own errors and any
unexpected exception into a problem: `{"type", "title", "status", "detail"}`, plus `errors` for a
request that fails validation. A response never carries a stack trace or an exception's message.

Every type is `PROBLEM_BASE + <slug>`, with a slug from Ticketly's list (never `about:blank`), so a
client can branch on the type alone.
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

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


async def _app_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return problem(exc.status, exc.detail, slug=exc.slug, title=exc.title, headers=exc.headers)


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    phrase = HTTPStatus(exc.status_code).phrase
    detail = exc.detail if isinstance(exc.detail, str) else phrase
    if exc.status_code == 404 and detail == phrase:
        detail = f"No route for {request.method} {request.url.path}"
    slug = HTTP_SLUGS.get(exc.status_code, SERVER_ERROR if exc.status_code >= 500 else "validation")
    return problem(exc.status_code, detail, slug=slug, headers=getattr(exc, "headers", None))


def _field(loc: tuple[Any, ...]) -> str:
    return ".".join(str(part) for part in loc)


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    if any(e["loc"][:1] == ("path",) for e in exc.errors()):
        # Ids are opaque: one that can't be parsed is one that doesn't exist.
        return problem(404, f"No such resource: {request.url.path}", slug="not-found")
    # Only where and what: never the input value, which may be a password.
    errors = [{"path": _field(e["loc"]), "message": e["msg"]} for e in exc.errors()]
    return problem(
        400, "The request is not valid", slug="validation", title="Invalid request", errors=errors
    )


async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
    # The traceback goes to the server log; the client gets a plain 500.
    logger.error("unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return problem(500, "Something went wrong on our side", slug=SERVER_ERROR)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unexpected)
