import re
from pathlib import Path

import pytest
from conftest import (
    JPEG,
    MAX_BYTES,
    PNG,
    SlowUpload,
    assert_error,
    make_client_for,
    make_event,
    stored_files,
)
from httpx import AsyncClient

STORED_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg)$")


# --- settings ------------------------------------------------------------------------------------


async def test_info_comes_from_the_settings(client: AsyncClient) -> None:
    r = await client.get("/info")
    assert r.status_code == 200, r.text
    assert r.json() == {"app_name": "Tickets API", "environment": "test", "debug": False}


async def test_environment_variables_reach_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings
    from app.main import create_app

    monkeypatch.setenv("TICKETS_APP_NAME", "Tickets From Env")
    monkeypatch.setenv("TICKETS_ENVIRONMENT", "prod")
    get_settings.cache_clear()
    try:
        async with make_client_for(create_app()) as c:
            r = await c.get("/info")
    finally:
        get_settings.cache_clear()
    assert r.json() == {"app_name": "Tickets From Env", "environment": "prod", "debug": False}


def test_get_settings_is_cached() -> None:
    from app.core.config import get_settings

    get_settings.cache_clear()
    assert get_settings() is get_settings(), "Put @lru_cache on get_settings"


# --- uploads -------------------------------------------------------------------------------------


async def test_upload_goes_to_the_configured_folder(client: AsyncClient, upload_dir: Path) -> None:
    event_id = await make_event(client)
    r = await client.post(
        f"/events/{event_id}/images", files={"file": ("poster.png", PNG, "image/png")}
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["event_id"] == event_id and body["content_type"] == "image/png"
    assert body["size"] == len(PNG)
    assert STORED_NAME.match(body["filename"]), body["filename"]
    assert (upload_dir / body["filename"]).read_bytes() == PNG, "Save into settings.upload_dir"
    got = await client.get(f"/events/{event_id}/images/{body['filename']}")
    assert got.status_code == 200 and got.content == PNG
    assert got.headers["content-type"] == "image/png"


async def test_jpeg_gets_jpg(client: AsyncClient) -> None:
    event_id = await make_event(client)
    r = await client.post(
        f"/events/{event_id}/images", files={"file": ("a.jpeg", JPEG, "image/jpeg")}
    )
    assert r.status_code == 201 and r.json()["filename"].endswith(".jpg"), r.text


async def test_upload_for_unknown_event(client: AsyncClient, upload_dir: Path) -> None:
    r = await client.post("/events/999/images", files={"file": ("p.png", PNG, "image/png")})
    assert_error(r, 404, "not_found")
    assert stored_files(upload_dir) == []


async def test_header_is_not_trusted(client: AsyncClient, upload_dir: Path) -> None:
    event_id = await make_event(client)
    fake = b"<html><script>alert('hi')</script></html>"
    r = await client.post(
        f"/events/{event_id}/images", files={"file": ("poster.png", fake, "image/png")}
    )
    assert_error(r, 415, "unsupported_media_type")
    assert stored_files(upload_dir) == []


async def test_traversal_names_stay_inside(
    client: AsyncClient, upload_dir: Path, tmp_path: Path
) -> None:
    event_id = await make_event(client)
    names = ["../../escape.png", "..\\..\\escape.png", str(tmp_path / "absolute.png")]
    for name in names:
        r = await client.post(
            f"/events/{event_id}/images", files={"file": (name, PNG, "image/png")}
        )
        assert r.status_code == 201, f"{name!r}: {r.status_code}"
        assert STORED_NAME.match(r.json()["filename"]), f"{name!r} -> {r.json()['filename']!r}"
    outside = [p for p in stored_files(tmp_path) if upload_dir not in p.parents]
    assert outside == [], f"Written outside the upload folder: {outside}"


async def test_extension_comes_from_the_bytes_not_the_name(
    client: AsyncClient, upload_dir: Path
) -> None:
    event_id = await make_event(client)
    for name in ["poster.html", "x.svg", "shell.php", "noext"]:
        r = await client.post(
            f"/events/{event_id}/images", files={"file": (name, PNG, "image/png")}
        )
        assert r.status_code == 201, f"{name!r}: {r.status_code} {r.text}"
        stored = r.json()["filename"]
        assert stored.endswith(".png"), (
            f"{name!r} was stored as {stored!r}: the checked type decides the extension"
        )
    assert all(p.suffix in {".png", ".jpg"} for p in stored_files(upload_dir))


async def test_file_too_big_leaves_nothing(client: AsyncClient, upload_dir: Path) -> None:
    event_id = await make_event(client)
    data = PNG + b"\x00" * (MAX_BYTES + 1 - len(PNG))
    r = await client.post(
        f"/events/{event_id}/images", files={"file": ("big.png", data, "image/png")}
    )
    assert_error(r, 413, "file_too_large")
    assert stored_files(upload_dir) == []


@pytest.mark.parametrize("with_length", [True, False], ids=["content-length", "chunked"])
async def test_huge_body_is_refused_early(client: AsyncClient, with_length: bool) -> None:
    event_id = await make_event(client)
    upload = SlowUpload(total_bytes=5_000_000)
    r = await client.post(
        f"/events/{event_id}/images",
        content=upload.body(),
        headers=upload.headers(with_length=with_length),
    )
    assert_error(r, 413, "file_too_large")
    limit = MAX_BYTES + 64 * 1024 + 2 * upload.chunk_size
    assert upload.sent <= limit, f"The app read {upload.sent} bytes of a 5 MB body"
