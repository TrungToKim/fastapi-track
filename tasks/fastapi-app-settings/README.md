# Task: fastapi-app-settings

The Tickets API reads its configuration with `os.environ.get(...)` all over `app/main.py`, with defaults typed in
by hand. One default is even a real-looking database password, and `/info` shows it to anyone. Move all of the
configuration into **one typed `Settings` class** in `app/core/config.py`, and read it everywhere through a
dependency.

Needs Docker: no

## What to do

1. In `app/core/config.py`, write `class Settings(BaseSettings)` (from `pydantic_settings`):
   - `model_config = SettingsConfigDict(env_prefix="TICKETS_", env_file=".env", extra="ignore")`
   - the fields:

     | Field | Type | Default | Rule |
     |---|---|---|---|
     | `app_name` | `str` | `"Tickets API"` | |
     | `environment` | `Literal["dev", "test", "prod"]` | `"dev"` | any other value fails |
     | `debug` | `bool` | `False` | |
     | `database_url` | `str` | none: **required** | |
     | `admin_token` | `SecretStr` | none: **required** | at least 16 characters |
     | `upload_dir` | `Path` | `Path("uploads")` | |
     | `max_upload_bytes` | `int` | `2_000_000` | greater than 0 |
     | `allowed_origins` | `list[str]` | `[]` | JSON in the variable: `["https://a.example"]` |

2. In the same file, write `get_settings()` with `@lru_cache`, so the environment is read once.
3. In `app/deps.py`: `SettingsDep = Annotated[Settings, Depends(get_settings)]`.
4. In `app/main.py`, remove every `os.environ` and use `settings: SettingsDep` in the endpoints:
   - `GET /info` answers `{"app_name", "environment", "debug", "max_upload_bytes"}` and **never** the database URL
     or the token;
   - `GET /admin/ping` needs the header `X-Admin-Token` equal to the `admin_token` setting
     (`secrets.compare_digest`); else `401`.
5. Don't create `Settings()` when a module is imported: the app must import even when no `TICKETS_*` variable is
   set, and tests can swap the settings with `app.dependency_overrides[get_settings]`.
6. Check the settings when the server **starts**: give the app a `lifespan` that calls
   `app.dependency_overrides.get(get_settings, get_settings)()`. A missing or bad value then stops the server with a
   clear `ValidationError` before it serves any request, instead of a 500 on the first request. Going through
   `dependency_overrides` lets a test's override reach startup too.

## What the tests check

- `TICKETS_*` variables fill the fields with the right types; variables without the prefix are ignored.
- Missing required values and bad values (`staging`, `0`, a short token) raise `ValidationError`.
- A `.env` file in the current folder is read, and a real environment variable beats it.
- `get_settings()` returns the same object until `get_settings.cache_clear()`.
- `/info` and `/admin/ping` read the settings through `Depends(get_settings)`, and `/info` leaks nothing secret.
- `app.main` imports with no `TICKETS_*` variables, but starting the app (its lifespan) raises `ValidationError`,
  unless a test overrides `get_settings`.

## Check your work

```
uv run task fastapi-app-settings
uv run ruff check tasks/fastapi-app-settings
```

To try it: put `TICKETS_DATABASE_URL=...` and `TICKETS_ADMIN_TOKEN=...` in a `.env` file in the repo root (Git
ignores `.env`), then run `uv run uvicorn app.main:app --reload --app-dir tasks/fastapi-app-settings` and open
http://127.0.0.1:8000/info.
