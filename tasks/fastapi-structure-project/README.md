# Task: fastapi-structure-project

The module 5b project. `app/main.py` is a working Tickets API (venues, events and event images) in **one file**.
Split it into a real project layout, and fix three problems on the way:

1. config is read with `os.environ` in many places;
2. every error has a different shape (`{"detail": ...}`, `{"message": ...}`, `{"error": "..."}`);
3. the image upload trusts the client: it believes the `Content-Type` header, reads the whole file into memory,
   and saves it under the client's file name.

Needs Docker: no

## The layout to build

```
app/
  main.py            create_app(settings=None) and app = create_app(); no endpoints here
  deps.py            shared dependencies: the settings and the data store of this app
  core/
    config.py        Settings (pydantic-settings) and get_settings() with @lru_cache
    errors.py        AppError and its subclasses, error_body(), register_error_handlers(app)
  models/            plain data classes: Venue, Event
  schemas/           Pydantic request and response bodies: VenueCreate, VenueOut, EventCreate, ...
  services/          the logic: create_event checks the venue and its capacity; saving images
  routers/
    health.py        GET /health, GET /info
    venues.py        /venues
    events.py        /events
    images.py        /events/{event_id}/images
```

You may add more modules (for example `core/limits.py` for the size limit middleware, or `services/store.py` for
the in-memory data).

## Rules (the tests check them by importing your modules)

- Each `routers/*.py` has `router = APIRouter(...)`, and every endpoint lives in a router. `main.py` only builds the
  app and includes the routers.
- **Routers don't import each other.** Code that two routers need goes into `services/` or `deps.py`.
- Nothing imports from `app.main`, and `services/`, `schemas/` and `models/` never import from `routers/`.
- **Config only through settings:** only `app/core/config.py` reads the environment (`os.environ`, `os.getenv`,
  `dotenv`), and only it defines a `BaseSettings` class. Other modules may use `os` for files (`os.replace`,
  `os.fsync`), never for config.
- The rules cover every import, including imports inside functions. The tests check what your modules import and
  which module reads `os.environ` while the app runs; an import hidden in a function is still against the rules.

## Behaviour

- **Settings** (`TICKETS_` prefix, `.env` file): `app_name` (`"Tickets API"`), `environment`
  (`"dev" | "test" | "prod"`, default `"dev"`), `debug` (`False`), `upload_dir` (`Path("uploads")`) and
  `max_upload_bytes` (`2_000_000`, greater than 0).
- **`create_app(settings=None)`** uses the given settings, or `get_settings()`. Everything in that app uses them:
  the endpoints, the upload folder and the size limit. Each call gets its **own empty data store** (keep it on
  `app.state`, not in module-level dicts).
- `GET /health` -> `{"status": "ok"}`; `GET /info` -> `{"app_name", "environment", "debug"}`.
- Venues: `GET /venues`, `POST /venues` (201; `name` and `city` 1-100 characters, `capacity` > 0),
  `GET /venues/{id}`.
- Events: `GET /events`, `POST /events` (201; `title`, `venue_id`, `starts_at`, `tickets` > 0), `GET /events/{id}`.
  An unknown venue gives 404 `Venue <id> not found`; more tickets than the venue's capacity gives 409.
- Images: `POST /events/{id}/images` (field `file`, 201) and `GET /events/{id}/images/{filename}`, with the rules
  of the `fastapi-event-images` task: sniff the magic bytes (PNG or JPEG only), generate the stored name, stream to
  `settings.upload_dir`, delete the file when it passes `max_upload_bytes`, and refuse a too-big body before
  reading it (Content-Length) or as soon as it passes the limit (chunked).

**Every error** has this body, with the right status code:

```json
{"error": {"code": "not_found", "message": "Venue 7 not found", "details": []}}
```

| When | Status | `code` | Notes |
|---|---|---|---|
| unknown venue, event, path or image | 404 | `not_found` | messages `Venue <id> not found`, `Event <id> not found` |
| wrong method | 405 | `method_not_allowed` | keep the `Allow` header |
| tickets > venue capacity | 409 | `capacity_exceeded` | |
| file or body too big | 413 | `file_too_large` | |
| not a PNG or JPEG | 415 | `unsupported_media_type` | |
| invalid body or parameters | 422 | `validation_error` | message `Invalid request`; `details` is a list of `{"loc": [...], "msg": "..."}` |
| any other exception | 500 | `internal_error` | message `Internal server error`; never the exception text |

Hint: one handler for your `AppError`, one for Starlette's `HTTPException` (FastAPI's 404 and 405 come from it), one
for `RequestValidationError`, and one for `Exception`.

## Check your work

```
uv run task fastapi-structure-project
uv run ruff check tasks/fastapi-structure-project
```

To try it: `uv run uvicorn app.main:app --reload --app-dir tasks/fastapi-structure-project` and open
http://127.0.0.1:8000/docs. Uploads go to `uploads/` in the folder where you started uvicorn. Don't commit that folder.
