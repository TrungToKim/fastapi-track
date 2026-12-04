"""Test helpers for fastapi-structure-project. You don't need to change this file."""

import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient, Response

MAX_BYTES = 100_000  # the file size limit the tests use
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
JPEG = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 4
BOUNDARY = "devtrail-test-boundary"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """No TICKETS_* variables and no .env file, unless a test sets them."""
    for key in list(os.environ):
        if key.startswith("TICKETS_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    yield


@pytest.fixture
def upload_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


def build_app(**settings: Any):
    """create_app() with Settings(**settings); fails clearly while the layout is missing."""
    try:
        from app.core.config import Settings
        from app.main import create_app
    except ImportError as e:
        pytest.fail(f"Build the layout first: {e}")
    return create_app(Settings(**settings))


@pytest.fixture
def api(upload_dir: Path):
    return build_app(upload_dir=upload_dir, max_upload_bytes=MAX_BYTES, environment="test")


@asynccontextmanager
async def make_client_for(api, raise_app_exceptions: bool = True) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=api, raise_app_exceptions=raise_app_exceptions)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def client(api) -> AsyncIterator[AsyncClient]:
    async with make_client_for(api) as c:
        yield c


def assert_error(r: Response, status: int, code: str) -> dict[str, Any]:
    """Checks the status and the shared error body. Returns body["error"]."""
    assert r.status_code == status, f"Expected {status}, got {r.status_code}: {r.text}"
    body = r.json()
    assert isinstance(body, dict) and set(body) == {"error"}, (
        f'The body must be {{"error": {{...}}}}, got {body}'
    )
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, (
        f"error needs exactly code, message and details, got {sorted(error)}"
    )
    assert error["code"] == code, f"Expected code {code!r}, got {error['code']!r}"
    assert isinstance(error["message"], str) and error["message"], "message is a non-empty string"
    assert isinstance(error["details"], list), "details is a list"
    return error


async def make_event(client: AsyncClient, tickets: int = 100) -> int:
    venue_body = {"name": "Blue Hall", "city": "Pune", "capacity": 500}
    venue = await client.post("/venues", json=venue_body)
    assert venue.status_code == 201, venue.text
    event = await client.post(
        "/events",
        json={
            "title": "Rock Night",
            "venue_id": venue.json()["id"],
            "starts_at": "2027-03-01T19:30:00",
            "tickets": tickets,
        },
    )
    assert event.status_code == 201, event.text
    return event.json()["id"]


def stored_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file()) if folder.exists() else []


class SlowUpload:
    """A multipart body sent in small chunks, which counts how much of it the app really read."""

    def __init__(self, total_bytes: int, chunk_size: int = 16 * 1024):
        self.total_bytes = total_bytes
        self.chunk_size = chunk_size
        self.sent = 0
        self.header = (
            f"--{BOUNDARY}\r\n"
            'Content-Disposition: form-data; name="file"; filename="big.png"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode()
        self.footer = f"\r\n--{BOUNDARY}--\r\n".encode()

    async def body(self) -> AsyncIterator[bytes]:
        for part in (self.header, PNG[:16]):
            self.sent += len(part)
            yield part
        left = self.total_bytes - 16
        while left > 0:
            part = b"\x00" * min(self.chunk_size, left)
            left -= len(part)
            self.sent += len(part)
            yield part
        self.sent += len(self.footer)
        yield self.footer

    def headers(self, with_length: bool) -> dict[str, str]:
        headers = {"content-type": f"multipart/form-data; boundary={BOUNDARY}"}
        if with_length:
            size = len(self.header) + self.total_bytes + len(self.footer)
            headers["content-length"] = str(size)
        return headers
