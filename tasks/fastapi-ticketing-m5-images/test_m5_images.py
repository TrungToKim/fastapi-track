"""Milestone 5: event images. The type from the bytes, a generated name, a body limit enforced
while streaming, cleanup on failure and abort, owner-only changes, safe serving, and concurrent
uploads that leave exactly one image."""

import asyncio
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import (
    PROBLEM_BASE,
    app_server,
    assert_problem,
    browser,
    buyer,
    fetch,
    make_api,
    make_event,
    organiser,
)

MAX = 100_000
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x01" * 200
JPEG = b"\xff\xd8\xff\xe0" + b"\x02" * 200
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x03" * 200
HTML = b"<html><script>alert(1)</script></html>"
BOUNDARY = "devtrailboundary"


@pytest.fixture
def upload_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


@pytest.fixture
async def app(db_url: str, provider, upload_dir: Path) -> AsyncIterator[Any]:
    async with httpx.AsyncClient(transport=provider.transport) as http:
        application = make_api(db_url, http, upload_dir=upload_dir, max_image_bytes=MAX)
        async with application.router.lifespan_context(application):
            yield application


@pytest.fixture
async def c(app) -> AsyncIterator[httpx.AsyncClient]:
    async with browser(app) as client:
        yield client


def files_in(folder: Path) -> list[Path]:
    """Every file under the folder, hidden partial files included."""
    return sorted(p for p in folder.rglob("*") if p.is_file()) if folder.exists() else []


async def _event(c, db_url: str, publish: bool = True) -> tuple[dict[str, Any], dict[str, str]]:
    olu = await organiser(db_url, f"olu-{secrets.token_hex(3)}@example.com")
    return await make_event(c, olu, publish=publish), olu


async def put(c, event_id: str, headers, data: bytes, name: str = "poster.png", ctype="image/png"):
    return await c.put(
        f"/events/{event_id}/image", files={"file": (name, data, ctype)}, headers=headers
    )


async def _stored(db_url: str, event_id: str) -> tuple[str | None, str | None]:
    [row] = await fetch(
        db_url, "SELECT image_name, image_type FROM events WHERE id::text = $1", event_id
    )
    return row["image_name"], row["image_type"]


@pytest.mark.parametrize(
    ("data", "ctype", "ext"),
    [(PNG, "image/png", ".png"), (JPEG, "image/jpeg", ".jpg"), (WEBP, "image/webp", ".webp")],
    ids=["png", "jpeg", "webp"],
)
async def test_an_image_is_stored_under_a_generated_name_and_served(
    c, db_url, upload_dir, data, ctype, ext
) -> None:
    event, olu = await _event(c, db_url)
    r = await put(c, event["id"], olu, data, name="My Poster.gif", ctype="application/x-anything")
    assert r.status_code == 200, r.text
    assert r.json() == {"eventId": event["id"], "contentType": ctype, "size": len(data)}, r.json()
    [stored] = files_in(upload_dir)
    assert stored.suffix == ext and "Poster" not in stored.name, (
        f"the stored name is generated, with the extension of the checked type: {stored.name}"
    )
    assert stored.read_bytes() == data
    got = await c.get(f"/events/{event['id']}/image")
    assert got.status_code == 200 and got.content == data, got.text[:200]
    assert got.headers["content-type"].split(";")[0] == ctype, got.headers
    assert got.headers.get("x-content-type-options") == "nosniff", got.headers


async def test_the_type_comes_from_the_bytes_not_the_client(c, db_url, upload_dir) -> None:
    event, olu = await _event(c, db_url)
    for data in [HTML, b"GIF89a" + b"\x00" * 50, b""]:
        body = assert_problem(await put(c, event["id"], olu, data, name="poster.png"), 415)
        assert body["type"] == PROBLEM_BASE + "unsupported-image", body
    assert files_in(upload_dir) == []
    assert await _stored(db_url, event["id"]) == (None, None)


async def test_names_from_the_client_never_reach_the_disk(c, db_url, tmp_path, upload_dir) -> None:
    event, olu = await _event(c, db_url)
    for name in ["../../escape.png", "..\\..\\escape.png", "/tmp/escape.png", "a/../../x.png"]:
        r = await put(c, event["id"], olu, PNG, name=name)
        assert r.status_code == 200, r.text
    outside = [p for p in files_in(tmp_path) if upload_dir not in p.parents]
    assert outside == [], f"a file was written outside the upload folder: {outside}"
    assert len(files_in(upload_dir)) == 1, "a replaced image's file is deleted"


async def test_one_byte_over_the_limit_is_413_and_leaves_nothing(c, db_url, upload_dir) -> None:
    event, olu = await _event(c, db_url)
    exact = PNG + b"\x00" * (MAX - len(PNG))
    assert (await put(c, event["id"], olu, exact)).status_code == 200
    name_before = await _stored(db_url, event["id"])
    body = assert_problem(await put(c, event["id"], olu, exact + b"\x00"), 413)
    assert body["type"] == PROBLEM_BASE + "too-large", body
    assert len(files_in(upload_dir)) == 1, (
        "a refused upload leaves no file (no partial file either)"
    )
    assert await _stored(db_url, event["id"]) == name_before, "a refused upload changes nothing"


class SlowUpload:
    """A multipart body sent in small chunks, which counts how much of it the app really read."""

    def __init__(self, total: int, chunk: int = 16 * 1024) -> None:
        self.total, self.chunk, self.sent = total, chunk, 0

    def head(self) -> bytes:
        return (
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; '
            'filename="big.png"\r\nContent-Type: image/png\r\n\r\n'
        ).encode() + PNG[:16]

    def foot(self) -> bytes:
        return f"\r\n--{BOUNDARY}--\r\n".encode()

    async def body(self) -> AsyncIterator[bytes]:
        self.sent += len(self.head())
        yield self.head()
        left = self.total
        while left > 0:
            part = b"\x00" * min(self.chunk, left)
            left -= len(part)
            self.sent += len(part)
            yield part
        self.sent += len(self.foot())
        yield self.foot()

    def headers(self, auth: dict[str, str], length: bool) -> dict[str, str]:
        out = {**auth, "content-type": f"multipart/form-data; boundary={BOUNDARY}"}
        if length:
            out["content-length"] = str(len(self.head()) + self.total + len(self.foot()))
        return out


@pytest.mark.parametrize("length", [True, False], ids=["content-length", "chunked"])
async def test_a_huge_body_is_refused_while_streaming(c, db_url, upload_dir, length) -> None:
    event, olu = await _event(c, db_url)
    upload = SlowUpload(5_000_000)
    r = await c.put(
        f"/events/{event['id']}/image", content=upload.body(), headers=upload.headers(olu, length)
    )
    body = assert_problem(r, 413)
    assert body["type"] == PROBLEM_BASE + "too-large", (
        f"every 413 is the same problem, however the limit was found: {body}"
    )
    limit = 0 if length else MAX + 64 * 1024 + 2 * upload.chunk
    assert upload.sent <= max(limit, 64 * 1024), (
        f"the app read {upload.sent} bytes of a 5 MB upload: refuse it "
        + ("before reading the body" if length else "as soon as the limit is passed")
    )
    assert files_in(upload_dir) == [] and await _stored(db_url, event["id"]) == (None, None)


async def test_an_aborted_upload_leaves_nothing(app, c, db_url, upload_dir) -> None:
    """The client goes away halfway through the body.

    With `UploadFile`, Starlette reads and parses the whole body before your endpoint runs, so an
    abort never reaches your code and this test passes on its own. It is here for a hand-rolled
    streaming parser (`request.stream()`) that writes bytes as they arrive: that one must delete
    what it wrote. The cleanup of an `UploadFile` design is what the 413 tests check."""
    event, olu = await _event(c, db_url)
    upload = SlowUpload(60_000)
    body = b"".join([upload.head(), b"\x00" * 30_000])  # the client goes away halfway
    messages = [
        {"type": "http.request", "body": body[:20_000], "more_body": True},
        {"type": "http.request", "body": body[20_000:], "more_body": True},
        {"type": "http.disconnect"},
    ]

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    headers = [(k.lower().encode(), v.encode()) for k, v in upload.headers(olu, False).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "https",
        "server": ("ticketly.test", 443),
        "client": ("127.0.0.1", 50000),
        "root_path": "",
        "path": f"/events/{event['id']}/image",
        "raw_path": f"/events/{event['id']}/image".encode(),
        "query_string": b"",
        "headers": headers,
    }
    try:
        await asyncio.wait_for(app(scope, receive, send), timeout=10)
    except Exception:  # the app may raise ClientDisconnect: what counts is what it left behind
        pass
    assert files_in(upload_dir) == [], f"an aborted upload left files: {files_in(upload_dir)}"
    assert await _stored(db_url, event["id"]) == (None, None)
    r = await put(c, event["id"], olu, PNG)
    assert r.status_code == 200, "the app keeps working after an abort"


async def test_only_the_organiser_changes_the_image(c, db_url, upload_dir) -> None:
    event, olu = await _event(c, db_url)
    kim = await organiser(db_url, "kim@example.com")
    bea = await buyer(db_url)
    assert (await put(c, event["id"], olu, PNG)).status_code == 200
    before = await _stored(db_url, event["id"])
    assert_problem(await put(c, event["id"], kim, JPEG), 404)
    assert_problem(await put(c, event["id"], bea, JPEG), 403)
    assert_problem(await put(c, event["id"], {}, JPEG), 401)
    assert_problem(await c.delete(f"/events/{event['id']}/image", headers=kim), 404)
    assert await _stored(db_url, event["id"]) == before and len(files_in(upload_dir)) == 1, (
        "a refused upload or delete must change nothing and write nothing"
    )
    r = await c.delete(f"/events/{event['id']}/image", headers=olu)
    assert r.status_code == 204, r.text
    assert files_in(upload_dir) == [] and await _stored(db_url, event["id"]) == (None, None)
    assert_problem(await c.get(f"/events/{event['id']}/image"), 404)
    assert_problem(await c.delete(f"/events/{event['id']}/image", headers=olu), 404)


async def test_a_drafts_image_is_visible_only_to_its_organiser(c, db_url) -> None:
    event, olu = await _event(c, db_url, publish=False)
    assert (await put(c, event["id"], olu, PNG)).status_code == 200
    assert (await c.get(f"/events/{event['id']}/image", headers=olu)).status_code == 200
    assert_problem(await c.get(f"/events/{event['id']}/image"), 404)
    kim = await organiser(db_url, "kim@example.com")
    assert_problem(await c.get(f"/events/{event['id']}/image", headers=kim), 404)


async def test_uploads_at_the_same_moment_leave_exactly_one_image(app, db_url, upload_dir) -> None:
    async with browser(app) as c:
        for _ in range(3):
            event, olu = await _event(c, db_url)
            images = [PNG + bytes([i]) * 100 for i in range(6)]
            results = await asyncio.gather(
                *(put(c, event["id"], olu, data, name="poster.png") for data in images)
            )
            assert [r.status_code for r in results] == [200] * 6, [r.text for r in results]
            name, _ = await _stored(db_url, event["id"])
            got = await c.get(f"/events/{event['id']}/image")
            assert got.content in images, "the image served is one of the uploads, complete"
            on_disk = [p for p in files_in(upload_dir) if p.name == name]
            assert len(on_disk) == 1 and on_disk[0].read_bytes() == got.content
            await c.delete(f"/events/{event['id']}/image", headers=olu)
            leftovers = files_in(upload_dir)
            assert leftovers == [], (
                f"6 uploads at once left {len(leftovers)} files after the image was deleted: lock "
                "the event row while you swap the image, and delete the file each upload replaced"
            )


@pytest.mark.time_limit(120)
async def test_uploads_through_two_processes_leave_exactly_one_image(db_url, tmp_path) -> None:
    """The same race as above, split between two app processes that share one upload folder (two
    workers behind one volume). A lock in one process's memory doesn't order the other's swaps:
    lock the event row."""
    shared = tmp_path / "shared-uploads"
    env = {"UPLOAD_DIR": str(shared), "MAX_IMAGE_BYTES": str(MAX)}
    with (
        app_server(db_url, tmp_path / "a", **env) as a,
        app_server(db_url, tmp_path / "b", **env) as b,
    ):
        async with (
            httpx.AsyncClient(base_url=a, timeout=60) as ca,
            httpx.AsyncClient(base_url=b, timeout=60) as cb,
        ):
            for _ in range(4):
                event, olu = await _event(ca, db_url)
                images = [PNG + bytes([i]) * 100 for i in range(10)]
                results = await asyncio.gather(
                    *(put((ca, cb)[i % 2], event["id"], olu, d) for i, d in enumerate(images))
                )
                assert [r.status_code for r in results] == [200] * 10, [r.text for r in results]
                r = await ca.delete(f"/events/{event['id']}/image", headers=olu)
                assert r.status_code == 204, r.text
                leftovers = files_in(shared)
                assert leftovers == [], (
                    f"10 uploads at once through two app processes left {len(leftovers)} files "
                    "after the image was deleted: each process only orders its own swaps unless "
                    "the event row is locked in the database"
                )
