"""Safe image uploads: a body limit while streaming, the type from the bytes, generated names.

- `MaxBodySizeMiddleware` refuses an upload body over the limit before the app reads it all: at
  once for a `Content-Length` over the limit, and after the limit for a chunked body. FastAPI reads
  the whole multipart body before the endpoint runs, so a size check in the endpoint comes too late.
- `sniff_image_type` decides PNG, JPEG or WebP from the first bytes, never from the client's
  `Content-Type` or file name.
- `write_image` streams the file into the upload folder under a name this app generates, in a
  partial file that is deleted if anything fails, and renamed into place only when complete.
"""

import re
from pathlib import Path

from fastapi import UploadFile
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import AppError

CHUNK_SIZE = 64 * 1024
MULTIPART_OVERHEAD = 16 * 1024  # room for the multipart headers around the file
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
STORED_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp)$")
UPLOAD_PATH = re.compile(r"^/events/[^/]+/image$")


class TooLarge(AppError):
    status = 413
    slug = "too-large"
    title = "Upload too large"


class UnsupportedImage(AppError):
    status = 415
    slug = "unsupported-image"
    title = "Unsupported image type"


def sniff_image_type(head: bytes) -> str | None:
    """TODO: "image/png" (89 50 4E 47 0D 0A 1A 0A), "image/jpeg" (FF D8 FF) or "image/webp" ("RIFF",
    four size bytes, "WEBP") from a file's first 12 bytes; None for anything else."""
    return None


class MaxBodySizeMiddleware:
    """413 for an image upload (PUT /events/{id}/image) whose body is bigger than the limit plus
    MULTIPART_OVERHEAD, without reading all of it.

    TODO: a Content-Length over the limit: answer the 413 problem at once, before reading the body.
    Without one (a chunked body): wrap `receive`, count the bytes of each "http.request" message,
    and raise HTTPException(413) as soon as the total passes the limit (FastAPI passes an
    HTTPException through its body parsing; any other exception there becomes a 400). Other
    requests pass straight through.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes + MULTIPART_OVERHEAD

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


async def write_image(file: UploadFile, folder: Path, max_bytes: int) -> tuple[str, str, int]:
    """TODO: stream the upload into `folder`; return (stored name, content type, size).

    - sniff the first bytes: not PNG, JPEG or WebP is UnsupportedImage (415);
    - the name is `secrets.token_hex(16)` plus the type's extension, never the client's file name;
    - write CHUNK_SIZE at a time into a partial file in `folder` (open it with "xb"), and rename it
      into place (os.replace) only when complete;
    - more than `max_bytes` is TooLarge (413); on any failure delete the partial file.
    """
    raise NotImplementedError


def stored_path(folder: Path, name: str) -> Path:
    """The path of a stored image; refuses any name this app didn't generate."""
    if not STORED_NAME.match(name):
        raise ValueError(f"not a stored image name: {name!r}")
    return folder / name
