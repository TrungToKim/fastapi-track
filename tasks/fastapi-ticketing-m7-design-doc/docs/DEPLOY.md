# Deploying Ticketly

Ticketly ships as one Docker image that runs two ways: as the API (Uvicorn) and as the one-shot
`migrate` step (Alembic). Compose (or any container platform) starts PostgreSQL, then `migrate`,
then the API.

## Build

Build the image from the Ticketly folder with `docker build -t ticketly:$(git rev-parse --short HEAD) .`.
Tag every build with the commit it came from, never only `latest`: the rollback below needs the
exact previous image. The build installs exactly `uv.lock` (`uv sync --locked --no-dev`), so a
lock file that no longer matches `pyproject.toml` fails the build instead of shipping surprises.
Push the tagged image to the registry the platform pulls from.

## Configuration

Everything that differs between environments comes from environment variables at run time, never
from the image. `DATABASE_URL` (a `postgresql+asyncpg://` URL) and `JWT_SECRET` (32 or more random
characters) are required and secret: keep them in the platform's secret store, or in an `.env`
file next to `compose.yaml` that is never committed. `UPLOAD_DIR` is where images are stored and
must be a persistent volume; `DRAIN_SECONDS` sets the drain after SIGTERM; the `OAUTH_*` settings
turn on Sign in with GitHub. A bad or missing setting stops the app at startup with a message that
names it.

## Deploy

1. Build and push the image (see Build).
2. Run the migrations once, with the new image: `docker compose run --rm migrate` (Compose also
   runs the `migrate` service before the app on `docker compose up`).
3. Start the new app containers: `docker compose up -d app`. Each one answers `/readyz` only when
   it reaches the database, so the platform sends traffic to it only then.
4. Old containers get SIGTERM: they answer 503 on `/readyz` for `DRAIN_SECONDS`, finish the
   requests in flight, and exit.

## Migrations

The `migrate` service runs `alembic upgrade head` once per deploy, before any new app container
starts; the app never changes the schema at startup. Write migrations as expand and contract: first
add what the new code needs (a nullable column, a new table) in a release that the old code still
works with, and only remove old columns in a later release. Then old and new app containers can run
side by side during a deploy, and a rollback of the code never needs a rollback of the schema.

## Rollback

Roll back by starting the previous image tag: `docker compose up -d app` with the image set to the
previous commit's tag. Because every migration is backward compatible (expand and contract), the
previous code runs on the current schema and the database stays where it is. Only when a migration
itself must be undone, run `alembic downgrade -1` with the image that contains it, after checking
that its downgrade keeps the data; never downgrade a schema that already holds data the old code
cannot read.

## Verify

After a deploy or a rollback, check `GET /readyz` (200 `{"status": "ready"}`) on the new containers,
watch the JSON request logs for 5xx responses, and run a smoke test: list the events, open one
event's seat map, and sign in with a test account. If `/readyz` stays 503 or errors climb, roll back
at once and investigate with the logs.
