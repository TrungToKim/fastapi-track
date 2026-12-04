"""Safe image uploads: a body size limit, real type checks, generated names, streaming to disk."""

from pathlib import Path

from fastapi import UploadFile
from starlette.types import ASGIApp, Receive, Scope, Send

CHUNK_SIZE = 64 * 1024  # read and write the file 64 KiB at a time
MULTIPART_OVERHEAD = 64 * 1024  # room for the multipart headers around the file
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg"}


def sniff_image_type(head: bytes) -> str | None:
    """Returns "image/png" or "image/jpeg" from the first bytes of a file, else None.

    TODO: check the magic bytes. A PNG starts with the 8 bytes 89 50 4E 47 0D 0A 1A 0A
    (b"\\x89PNG\\r\\n\\x1a\\n"); a JPEG starts with FF D8 FF. Never trust the Content-Type header.
    """
    return None


class MaxBodySizeMiddleware:
    """Answers 413 when a request body is bigger than max_bytes, without reading all of it.

    TODO:
    - Content-Length header bigger than max_bytes: answer 413 at once, never call the app.
    - No Content-Length (a chunked body): count the bytes of each "http.request" message as the
      app receives them, and raise HTTPException(413) as soon as the count passes max_bytes.
    Right now it lets every request through.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


async def save_upload(file: UploadFile, dest_dir: Path, max_bytes: int) -> tuple[str, str, int]:
    """Streams an uploaded image into dest_dir. Returns (stored name, content type, size).

    TODO:
    - Read the first bytes and sniff the type: not PNG or JPEG -> HTTPException(415).
    - Make a new name: 32 random hex characters plus ".png" or ".jpg" (secrets.token_hex(16)).
      Never use file.filename in the path.
    - Create dest_dir if needed, then copy the file CHUNK_SIZE bytes at a time. When the size passes
      max_bytes: delete the half-written file and raise HTTPException(413).
    """
    raise NotImplementedError
