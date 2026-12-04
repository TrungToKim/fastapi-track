"""Domain errors and their handler. You don't need to change this file.

Services raise `NotFoundError` or `ConflictError`; the handler turns them into `{"error": {"code":
..., "message": ...}}` with the right status code.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class AppError(Exception):
    status_code = 400

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class NotFoundError(AppError):
    status_code = 404

    def __init__(self, message: str) -> None:
        super().__init__("not_found", message)


class ConflictError(AppError):
    """409. `code` names the conflict: "venue_exists", "capacity_exceeded", "duplicate_seat" or
    "seat_taken".
    """

    status_code = 409


async def app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    body = {"error": {"code": exc.code, "message": exc.message}}
    return JSONResponse(body, status_code=exc.status_code)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
