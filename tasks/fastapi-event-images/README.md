# Task: fastapi-event-images

Let event organisers upload a poster image for an event, and make the upload **safe**. An upload endpoint is one of
the easiest ways to attack a server: huge bodies fill the disk or memory, a "picture" that is really HTML or a
script gets served to other users, and a file name like `../../app/main.py` overwrites your code. Your job is to
block all three.

Needs Docker: no

## What is already here

- `app/core/config.py`: the settings (`upload_dir`, `max_upload_bytes`, read from `TICKETS_*` environment
  variables).
- `app/main.py`: `create_app(settings)` builds the app. It keeps two events in memory (ids 1 and 2), adds
  `MaxBodySizeMiddleware` and includes the images router. Tests call `create_app` with their own settings: a
  temporary upload folder and a limit of 100 000 bytes.
- `app/deps.py`: dependencies for the settings, the event (404 for an unknown id) and the image index.
- `app/routers/images.py`: `GET /events/{event_id}/images/{filename}` is done. The upload endpoint is a TODO.

## What to do

Fill in the three TODOs in `app/uploads.py`, then the endpoint in `app/routers/images.py`.

1. **`sniff_image_type(head)`**: decide the type from the file's first bytes (its "magic bytes"), never from the
   `Content-Type` header or the file name, which the client chooses. Return `"image/png"` for
   `89 50 4E 47 0D 0A 1A 0A`, `"image/jpeg"` for `FF D8 FF`, and `None` for anything else.
2. **`MaxBodySizeMiddleware`**: FastAPI reads the whole multipart body before your endpoint runs, so a size check
   inside the endpoint comes too late. This small ASGI middleware sits in front:
   - a `Content-Length` header bigger than `max_bytes`: answer `413` at once, without reading the body;
   - no `Content-Length` (a chunked body): wrap `receive`, add up the size of each `http.request` message, and
     raise `HTTPException(413)` as soon as the total passes `max_bytes`.
3. **`save_upload(file, dest_dir, max_bytes)`**:
   - read the first bytes and sniff them: not PNG or JPEG gives `415`;
   - make the stored name yourself: `secrets.token_hex(16)` plus `.png` or `.jpg`. Never put `file.filename` in a
     path;
   - create `dest_dir` if needed and copy the file in chunks of `CHUNK_SIZE` (streaming: the file never sits in
     memory all at once);
   - when the size passes `max_bytes`, delete the half-written file and raise `413`;
   - return `(stored name, content type, size)`.
4. **`POST /events/{event_id}/images`** (status `201`): a multipart form with one file field named `file`. Save it
   with `save_upload(file, settings.upload_dir, settings.max_upload_bytes)`, add the name to the image index for the
   event, and answer `{"event_id": 1, "filename": "<stored name>", "content_type": "image/png", "size": 1032}`.
   An unknown event answers `404`, and nothing is saved.

## What the tests check

- PNG and JPEG uploads are saved in `upload_dir` with a generated name, and can be downloaded again.
- HTML sent as `poster.png` with `Content-Type: image/png` gets `415`.
- Names such as `../../escape.png`, `..\..\escape.png` or an absolute path never write outside `upload_dir`.
- A file one byte over the limit gets `413` and leaves no file behind.
- A 5 MB body is refused after reading only a small part of it, with and without `Content-Length`.

## Check your work

```
uv run task fastapi-event-images
uv run ruff check tasks/fastapi-event-images
```

To try it in a browser: `uv run uvicorn app.main:app --reload --app-dir tasks/fastapi-event-images`, open
http://127.0.0.1:8000/docs and upload an image to event 1. Files go to `uploads/` in the folder where you started
uvicorn. Don't commit that folder.
