# Task: fastapi-alembic-migrations

The Tickets API is live, and its database is at revision `0001_initial` with real data in it. Two changes are
needed:

- **seats:** split `label` (`"A12"`, `"AA101"`) into `row_label` (`"A"`, `"AA"`) and `seat_number` (`12`, `101`);
- **events:** add `ends_at`, and fill it for the existing events with `starts_at + 2 hours`.

Write the change as an Alembic migration that keeps every row, and a downgrade that gives the old schema and the
old data back.

Needs Docker: yes (postgres)

## Steps

Run every command from the repo root. `-c` points Alembic at this task's `alembic.ini`.

1. Start PostgreSQL: `docker compose up -d --wait`.
2. **TODO 1:** in `migrations/env.py`, set `target_metadata` to `Base.metadata` from `app.models`.
3. Bring your database to the production state and look at it:
   ```
   uv run alembic -c tasks/fastapi-alembic-migrations/alembic.ini upgrade head
   uv run alembic -c tasks/fastapi-alembic-migrations/alembic.ini current
   ```
4. **TODO 2 and 3:** change the models (rules below).
5. Generate the migration:
   ```
   uv run alembic -c tasks/fastapi-alembic-migrations/alembic.ini revision --autogenerate -m "seat rows and event end times"
   ```
6. **Review the generated file.** Autogenerate compares models with the database; it doesn't know your data.
   Read every line and fix what would break on a table with rows or lose data. Hints: what happens to existing rows
   when a NOT NULL column is added? What does "drop column label" do to the seat labels? Which of your new rules
   did autogenerate not write at all?
7. Try it on data: insert a few venues, events and seats at 0001 (`docker compose exec postgres psql -U devtrail`),
   then `upgrade head`, `downgrade -1`, and `upgrade head` again, and look at the rows each time.
8. `uv run task fastapi-alembic-migrations` and `uv run ruff check tasks/fastapi-alembic-migrations`.

## The new schema

| Table | Column | Rules |
|---|---|---|
| `seats` | `row_label` String(3), `seat_number` Integer | both NOT NULL; CHECK `seat_number > 0` (name it `seat_number_positive`); UNIQUE (`event_id`, `row_label`, `seat_number`) instead of UNIQUE (`event_id`, `label`); `label` is gone |
| `events` | `ends_at` DateTime(timezone=True) | NOT NULL; CHECK `ends_at > starts_at` (name it `ends_after_start`) |

Every existing label is one to three capital letters followed by digits (the API checked that). New columns have no
server default once the migration is done: existing rows get their values from the data.

## What the tests check

- **One new revision on top of `0001_initial`.** Don't edit `0001_initial`: it has already run in production.
- **From an empty database,** `upgrade head` gives exactly your models: autogenerate (and `alembic check`, through
  your `env.py`) finds nothing left to do.
- **On a database at 0001 with data,** `upgrade head` keeps every seat (same ids, prices and bookings), splits each
  label correctly and sets `ends_at` to `starts_at + 2 hours`.
- **The database enforces the new rules:** NOT NULL, both CHECKs and the new UNIQUE.
- **`downgrade 0001_initial`** rebuilds every label exactly (`"AA101"`), restores UNIQUE (`event_id`, `label`) and
  drops the new columns; `upgrade head` works again afterwards. `downgrade base` drops every table.

Each test runs your migrations in a new, empty database (`devtrail_test_<random>`), so your own database keeps
whatever you did in step 7.

## Good habits for data migrations

- Write the backfill as SQL (`op.execute("UPDATE ...")`): one statement for the whole table, and it also works with
  `alembic upgrade head --sql`.
- Don't import your app's models in a migration. The models change later; the migration must keep working as it is
  today.
- New revision files are formatted by ruff automatically (a post-write hook in `alembic.ini`).
