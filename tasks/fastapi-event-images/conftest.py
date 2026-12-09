"""Test helpers for fastapi-event-images. You don't need to change this file."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app

MAX_BYTES = 100_000  # the file size limit the tests use
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
JPEG = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 4
BOUNDARY = "devtrail-test-boundary"


@pytest.fixture
def upload_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


@pytest.fixture
def client_app(upload_dir: Path):
    return create_app(Settings(upload_dir=upload_dir, max_upload_bytes=MAX_BYTES))


@pytest.fixture
async def client(client_app) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=client_app), base_url="http://test") as c:
        yield c


def stored_files(folder: Path) -> list[Path]:
    """Every file under folder (empty when the folder does not exist)."""
    return sorted(p for p in folder.rglob("*") if p.is_file()) if folder.exists() else []


def files_outside(tmp_path: Path, upload_dir: Path) -> list[Path]:
    """Files written under tmp_path but not inside the upload folder."""
    return [p for p in stored_files(tmp_path) if upload_dir not in p.parents]


class SlowUpload:
    """A multipart body sent in small chunks, which counts how much of it the app really read."""

    def __init__(self, total_bytes: int, chunk_size: int = 16 * 1024, filename: str = "big.png"):
        self.total_bytes = total_bytes
        self.chunk_size = chunk_size
        self.filename = filename
        self.sent = 0

    def _header(self) -> bytes:
        return (
            f"--{BOUNDARY}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{self.filename}"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode()

    def _footer(self) -> bytes:
        return f"\r\n--{BOUNDARY}--\r\n".encode()

    def length(self) -> int:
        return len(self._header()) + self.total_bytes + len(self._footer())

    async def body(self) -> AsyncIterator[bytes]:
        for part in (self._header(), PNG[:16]):
            self.sent += len(part)
            yield part
        left = self.total_bytes - 16
        while left > 0:
            part = b"\x00" * min(self.chunk_size, left)
            left -= len(part)
            self.sent += len(part)
            yield part
        self.sent += len(self._footer())
        yield self._footer()

    def headers(self, with_length: bool) -> dict[str, str]:
        headers = {"content-type": f"multipart/form-data; boundary={BOUNDARY}"}
        if with_length:
            headers["content-length"] = str(self.length())
        return headers
