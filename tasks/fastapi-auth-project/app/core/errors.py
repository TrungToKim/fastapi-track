"""Domain errors and their handler. You don't need to change this file.

Raise them anywhere; the handler turns them into `{"error": {"code": ..., "message": ...}}` with the
right status code and the error's headers.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class AppError(Exception):
    status_code = 400

    def __init__(self, code: str, message: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.headers = headers


class NotFoundError(AppError):
    status_code = 404

    def __init__(self, message: str) -> None:
        super().__init__("not_found", message)


class ConflictError(AppError):
    """409. `code` names the conflict: "venue_exists", "seat_taken", "email_taken", ..."""

    status_code = 409


class AuthError(AppError):
    """401: we don't know who this is (no token, a bad or expired token, a wrong password)."""

    status_code = 401

    def __init__(self, code: str, message: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(code, message, headers or {"WWW-Authenticate": "Bearer"})


class InvalidRefreshToken(AuthError):
    """401 for every refresh token that fails: missing, unknown, expired, revoked, reused."""

    def __init__(self) -> None:
        super().__init__("invalid_refresh_token", "The refresh token is invalid or expired")


class ForbiddenError(AppError):
    """403: we know who this is, and they may not do this."""

    status_code = 403


async def app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    body = {"error": {"code": exc.code, "message": exc.message}}
    return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
