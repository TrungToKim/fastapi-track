import re
from pathlib import Path

from conftest import JPEG, MAX_BYTES, PNG, SlowUpload, files_outside, stored_files
from httpx import AsyncClient

from app.uploads import sniff_image_type

STORED_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg)$")
URL = "/events/1/images"


# --- type sniffing -------------------------------------------------------------------------------


def test_sniff_knows_png_and_jpeg() -> None:
    assert sniff_image_type(PNG[:16]) == "image/png"
    assert sniff_image_type(JPEG[:16]) == "image/jpeg"


def test_sniff_rejects_other_bytes() -> None:
    assert sniff_image_type(b"<html><script>alert(1)</script>") is None
    assert sniff_image_type(b"GIF89a.......") is None
    assert sniff_image_type(b"") is None
    assert sniff_image_type(b"\x89PNG") is None, "A PNG needs all 8 signature bytes"


# --- happy path ----------------------------------------------------------------------------------


async def test_png_upload_is_stored(client: AsyncClient, upload_dir: Path) -> None:
    r = await client.post(URL, files={"file": ("poster.png", PNG, "image/png")})
    assert r.status_code == 201, f"Got {r.status_code}: {r.text}"
    body = r.json()
    assert body["event_id"] == 1
    assert body["content_type"] == "image/png"
    assert body["size"] == len(PNG)
    assert STORED_NAME.match(body["filename"]), f"Stored name {body['filename']!r} is not generated"
    saved = upload_dir / body["filename"]
    assert saved.is_file(), "The file must be saved in settings.upload_dir"
    assert saved.read_bytes() == PNG


async def test_jpeg_upload_gets_jpg_extension(client: AsyncClient, upload_dir: Path) -> None:
    r = await client.post(URL, files={"file": ("photo.jpeg", JPEG, "image/jpeg")})
    assert r.status_code == 201, r.text
    assert r.json()["filename"].endswith(".jpg")
    assert r.json()["content_type"] == "image/jpeg"


async def test_file_of_exactly_the_limit_is_accepted(client: AsyncClient) -> None:
    data = PNG + b"\x00" * (MAX_BYTES - len(PNG))
    r = await client.post(URL, files={"file": ("max.png", data, "image/png")})
    assert r.status_code == 201, f"A file of exactly the limit is allowed, got {r.status_code}"
    assert r.json()["size"] == MAX_BYTES


async def test_uploaded_image_can_be_downloaded(client: AsyncClient) -> None:
    r = await client.post(URL, files={"file": ("poster.png", PNG, "image/png")})
    name = r.json()["filename"]
    got = await client.get(f"{URL}/{name}")
    assert got.status_code == 200
    assert got.content == PNG
    assert got.headers["content-type"] == "image/png"


async def test_same_original_name_never_overwrites(client: AsyncClient, upload_dir: Path) -> None:
    r1 = await client.post(URL, files={"file": ("poster.png", PNG, "image/png")})
    r2 = await client.post(URL, files={"file": ("poster.png", JPEG, "image/jpeg")})
    assert r1.status_code == r2.status_code == 201
    assert r1.json()["filename"] != r2.json()["filename"]
    assert len(stored_files(upload_dir)) == 2


# --- not found and validation --------------------------------------------------------------------


async def test_unknown_event_is_404_and_saves_nothing(
    client: AsyncClient, upload_dir: Path
) -> None:
    r = await client.post("/events/99/images", files={"file": ("poster.png", PNG, "image/png")})
    assert r.status_code == 404, f"Got {r.status_code}"
    assert stored_files(upload_dir) == []


async def test_missing_file_is_422(client: AsyncClient) -> None:
    r = await client.post(URL, data={"other": "x"})
    assert r.status_code == 422


# --- security: type ------------------------------------------------------------------------------


async def test_content_type_header_is_not_trusted(client: AsyncClient, upload_dir: Path) -> None:
    fake = b"<html><script>alert('hi')</script></html>"
    r = await client.post(URL, files={"file": ("poster.png", fake, "image/png")})
    assert r.status_code == 415, (
        f"Got {r.status_code}: the header and the name say PNG, but the bytes are HTML. "
        "Check the magic bytes."
    )
    assert stored_files(upload_dir) == []


async def test_gif_is_rejected(client: AsyncClient, upload_dir: Path) -> None:
    r = await client.post(URL, files={"file": ("anim.gif", b"GIF89a" + b"\x00" * 50, "image/gif")})
    assert r.status_code == 415
    assert stored_files(upload_dir) == []


# --- security: file names ------------------------------------------------------------------------


async def test_path_traversal_names_stay_in_upload_dir(
    client: AsyncClient, upload_dir: Path, tmp_path: Path
) -> None:
    names = ["../../escape.png", "..\\..\\escape.png", str(tmp_path / "absolute.png"), "a/b/c.png"]
    for name in names:
        r = await client.post(URL, files={"file": (name, PNG, "image/png")})
        assert r.status_code == 201, f"{name!r}: got {r.status_code}"
        assert STORED_NAME.match(r.json()["filename"]), (
            f"{name!r} was stored as {r.json()['filename']!r}: generate the name yourself"
        )
    assert files_outside(tmp_path, upload_dir) == [], "A file was written outside the upload dir"
    assert all(p.parent == upload_dir for p in stored_files(upload_dir))
    assert len(stored_files(upload_dir)) == len(names)


async def test_extension_comes_from_the_bytes_not_the_name(
    client: AsyncClient, upload_dir: Path
) -> None:
    for name in ["poster.html", "x.svg", "shell.php", "noext"]:
        r = await client.post(URL, files={"file": (name, PNG, "image/png")})
        assert r.status_code == 201, f"{name!r}: got {r.status_code}"
        stored = r.json()["filename"]
        assert stored.endswith(".png"), (
            f"{name!r} was stored as {stored!r}: the checked type decides the extension, "
            "never the client's file name"
        )
    assert all(p.suffix in {".png", ".jpg"} for p in stored_files(upload_dir))


async def test_download_refuses_names_it_did_not_make(
    client: AsyncClient, upload_dir: Path
) -> None:
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / "secret.txt").write_text("db password")
    r = await client.get(f"{URL}/secret.txt")
    assert r.status_code in (404, 422), f"Got {r.status_code}"
    r = await client.post(URL, files={"file": ("poster.png", PNG, "image/png")})
    name = r.json()["filename"]
    other = await client.get(f"/events/2/images/{name}")
    assert other.status_code == 404, "An image of event 1 must not be served for event 2"


# --- security: size ------------------------------------------------------------------------------


async def test_file_one_byte_too_big_is_413_and_leaves_nothing(
    client: AsyncClient, upload_dir: Path
) -> None:
    data = PNG + b"\x00" * (MAX_BYTES + 1 - len(PNG))
    r = await client.post(URL, files={"file": ("big.png", data, "image/png")})
    assert r.status_code == 413, f"Got {r.status_code}"
    assert stored_files(upload_dir) == [], "Delete the half-written file when it is too big"


async def test_huge_body_with_content_length_is_refused_early(client: AsyncClient) -> None:
    upload = SlowUpload(total_bytes=5_000_000)
    r = await client.post(URL, content=upload.body(), headers=upload.headers(with_length=True))
    assert r.status_code == 413, f"Got {r.status_code}"
    assert upload.sent < 50_000, (
        f"The app read {upload.sent} bytes of a 5 MB body. With a Content-Length over the limit, "
        "answer 413 before reading the body."
    )


async def test_huge_chunked_body_is_cut_off(client: AsyncClient, upload_dir: Path) -> None:
    upload = SlowUpload(total_bytes=5_000_000)
    r = await client.post(URL, content=upload.body(), headers=upload.headers(with_length=False))
    assert r.status_code == 413, f"Got {r.status_code}"
    limit = MAX_BYTES + 64 * 1024
    assert upload.sent <= limit + 2 * upload.chunk_size, (
        f"The app read {upload.sent} bytes of a 5 MB body without Content-Length. "
        "Count the bytes as they arrive and stop after the limit."
    )
    assert stored_files(upload_dir) == []
