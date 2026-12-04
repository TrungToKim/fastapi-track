"""Safe image uploads: a body limit while streaming, the type from the bytes, generated names.

- `MaxBodySizeMiddleware` refuses an upload body over the limit before the app reads it all: at
  once for a `Content-Length` over the limit, and after the limit for a chunked body. FastAPI reads
  the whole multipart body before the endpoint runs, so a size check in the endpoint comes too late.
- `sniff_image_type` decides PNG, JPEG or WebP from the first bytes, never from the client's
  `Content-Type` or file name.
- `write_image` streams the file into the upload folder under a name this app generates, in a
  partial file that is deleted if anything fails, and renamed into place only when complete.
"""

import os
import re
import secrets
from http import HTTPStatus
from pathlib import Path

from fastapi import HTTPException, UploadFile
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import AppError, problem

CHUNK_SIZE = 64 * 1024
MULTIPART_OVERHEAD = 16 * 1024  # room for the multipart headers around the file
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
STORED_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp)$")
UPLOAD_PATH = re.compile(r"^/events/[^/]+/image$")


class TooLarge(AppError):
    """The same type, title and detail as the middleware's two 413s: one 413, one problem."""

    status = 413
    slug = "too-large"
    title = HTTPStatus(413).phrase


class UnsupportedImage(AppError):
    status = 415
    slug = "unsupported-image"
    title = "Unsupported image type"


def sniff_image_type(head: bytes) -> str | None:
    """ "image/png", "image/jpeg" or "image/webp" from a file's first 12 bytes, else None."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


class MaxBodySizeMiddleware:
    """413 for an image upload whose body is bigger than the limit, without reading all of it."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes + MULTIPART_OVERHEAD

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not (
            scope["method"] == "PUT" and UPLOAD_PATH.match(scope["path"])
        ):
            await self.app(scope, receive, send)
            return
        for name, value in scope["headers"]:
            if name == b"content-length" and value.isdigit() and int(value) > self.max_bytes:
                response = problem(413, "The upload is too large", slug="too-large")
                await response(scope, receive, send)
                return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # An HTTPException: FastAPI passes it through its body parsing untouched (any
                    # other exception there becomes a 400 "error parsing the body").
                    raise HTTPException(status_code=413, detail="The upload is too large")
            return message

        await self.app(scope, limited_receive, send)


async def write_image(file: UploadFile, folder: Path, max_bytes: int) -> tuple[str, str, int]:
    """Streams an uploaded image into `folder`. Returns (stored name, content type, size).

    The name is generated; the client's file name is never part of a path. The bytes go to a hidden
    partial file first, renamed into place when complete: a failure or an abort leaves nothing.
    """
    head = await file.read(12)
    content_type = sniff_image_type(head)
    if content_type is None:
        raise UnsupportedImage("Only PNG, JPEG and WebP images are accepted")
    folder.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16) + EXTENSIONS[content_type]
    partial = folder / f".{name}.part"
    size = 0
    try:
        with partial.open("xb") as out:  # "x": never overwrite an existing file
            chunk = head
            while chunk:
                size += len(chunk)
                if size > max_bytes:
                    raise TooLarge(f"An image may be at most {max_bytes} bytes")
                out.write(chunk)
                chunk = await file.read(CHUNK_SIZE)
        os.replace(partial, folder / name)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return name, content_type, size


def stored_path(folder: Path, name: str) -> Path:
    """The path of a stored image; refuses any name this app didn't generate."""
    if not STORED_NAME.match(name):
        raise ValueError(f"not a stored image name: {name!r}")
    return folder / name
