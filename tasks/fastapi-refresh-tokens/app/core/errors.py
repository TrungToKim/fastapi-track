"""Domain errors and their handler. You don't need to change this file.

Raise them anywhere; the handler turns them into `{"error": {"code": ..., "message": ...}}` with the
right status code. `AuthError` (401) also sends `WWW-Authenticate: Bearer`.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class AppError(Exception):
    status_code = 400
    headers: dict[str, str] | None = None

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ConflictError(AppError):
    status_code = 409


class AuthError(AppError):
    """401: we don't know who this is (no token, a bad token, a wrong password)."""

    status_code = 401
    headers = {"WWW-Authenticate": "Bearer"}


class InvalidRefreshToken(AuthError):
    """401 for every refresh token that can't be used: unknown, expired, revoked or reused.

    One answer for all of them: the client can only log in again, and an attacker learns nothing.
    """

    def __init__(self) -> None:
        super().__init__("invalid_refresh_token", "The refresh token is invalid or expired")


async def app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    body = {"error": {"code": exc.code, "message": exc.message}}
    return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
