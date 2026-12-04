# Task: fastapi-ticketing-m5-images

Ticketly, milestone 5: event images. Organisers upload a poster for their event; everyone who may see the event can
fetch it. An upload route is one of the easiest ways into a server: huge bodies fill the disk, a "picture" that is
really HTML gets served to other users, a file name like `../../app/main.py` overwrites code, and half-written files
pile up. The tests try all of them.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The image tests use a temporary
upload folder and a limit of 100 000 bytes.

## What you get

Milestone 4's reference solution, plus:

- `app/core/config.py`: `UPLOAD_DIR` (default `uploads`) and `MAX_IMAGE_BYTES` (default 2 000 000).
- `app/routers/images.py`: the routes, written. They call your services. `app/main.py` adds the body-size middleware.
- `app/core/uploads.py`: the constants, the 413 and 415 errors and `stored_path`.
- **Your files:** `image_name` and `image_type` on `Event` (`app/models.py`) and a migration (`0004`), and the TODOs in
  `app/core/uploads.py` and `app/services/images.py`.

Your module 5b drill `fastapi-event-images` is most of the upload code.

## Routes

| Route | Who | Answer |
|---|---|---|
| `PUT /events/{id}/image` (multipart, field `file`) | the event's organiser | 200 `{eventId, contentType, size}`; replaces any earlier image; 413 `too-large` over the limit (the same problem however the limit was found); 415 `unsupported-image` not PNG, JPEG or WebP |
| `GET /events/{id}/image` | as `GET /events/{id}` (a draft only for its organiser) | the file, with its stored `Content-Type` and `X-Content-Type-Options: nosniff`; 404 without an image |
| `DELETE /events/{id}/image` | the event's organiser | 204; 404 without an image |

Another organiser gets 404, a buyer 403, a stranger 401, and none of them writes anything to disk.

## Build

1. **The type from the bytes** (`sniff_image_type`): PNG `89 50 4E 47 0D 0A 1A 0A`, JPEG `FF D8 FF`, WebP `RIFF` + 4
   bytes + `WEBP`. Never the client's `Content-Type` or file name.
2. **A limit while streaming** (`MaxBodySizeMiddleware`). FastAPI reads the whole multipart body before the endpoint
   runs, so a check in the endpoint comes too late. A `Content-Length` over the limit is a 413 before the body is
   read; a chunked body is cut off as soon as the bytes counted pass the limit (raise `HTTPException(413)`: FastAPI
   lets it through its body parsing, while any other exception there becomes a 400).
3. **A generated name, no leftovers** (`write_image`): `secrets.token_hex(16)` and the checked type's extension; the
   bytes go to a partial file in the upload folder, renamed into place only when complete. Too big, the wrong type, an
   error or a client that goes away halfway: nothing is left on disk and the event is unchanged. With `UploadFile`,
   Starlette parses the whole body before your code runs, so an abort never reaches it: the abort test is there for
   a hand-rolled streaming parser (`request.stream()`), and the 413 tests are what check your cleanup.
4. **Owner-only replace and delete, one image at a time** (`app/services/images.py`). Check the owner before writing;
   write the file; lock the event row, point it at the new file, commit; then delete the file it replaced. Six uploads
   at the same moment must all answer 200 and leave exactly one file, the one the row points at; so must ten split
   between two app processes that share the upload folder, where a lock in one process's memory orders nothing.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-ticketing-m5-images
uv run ruff check tasks/fastapi-ticketing-m5-images
uv run mypy tasks/fastapi-ticketing-m5-images/app
```

The earlier milestones' tests are here too. You may carry on in your own code instead of this starter: copy your
`app/` and `migrations/` here, keeping this folder's tests, `conftest.py`, `fake_github.py` and the files listed under
"What you get".
