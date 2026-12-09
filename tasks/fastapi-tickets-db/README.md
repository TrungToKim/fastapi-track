# Task: fastapi-tickets-db

Put the Tickets API on **PostgreSQL with async SQLAlchemy**. The routers and schemas are written; you write the
models' constraints and relationships, the engine and session code, and the services.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests create their own
database (`devtrail_test_<random>`), build the tables from your models, and drop the database at the end.

## What to write

| File | TODO |
|---|---|
| `app/models/venue.py`, `event.py`, `seat.py` | constraints and relationships (tables below) |
| `app/core/db.py` | `make_engine(url, echo=False)` and `make_sessionmaker(engine)` |
| `app/main.py` | the lifespan: create the engine and the session factory, dispose of the engine on shutdown |
| `app/deps.py` | `get_session`: one `AsyncSession` per request, always closed |
| `app/services/venues.py`, `events.py`, `bookings.py` | the queries and transactions |

## Tables

The tests write to these tables with plain SQL, so the database must enforce every rule, not only Pydantic.

| Table | Columns | Rules in the database |
|---|---|---|
| `venues` | `id`, `name` (100), `city` (100), `capacity` | `name` UNIQUE; CHECK `capacity > 0` |
| `events` | `id`, `venue_id`, `title` (200), `starts_at` (with time zone) | `venue_id` → `venues.id`; deleting a venue that has events fails |
| `seats` | `id`, `event_id`, `label` (10), `price_cents`, `booked_by` (200, NULL = free) | `event_id` → `events.id` ON DELETE CASCADE; UNIQUE (`event_id`, `label`); CHECK `price_cents >= 0` |

Every column except `booked_by` is NOT NULL. `models/base.py` has a naming convention, so give each
`CheckConstraint` a `name=`.

Relationships: `Venue.events` ↔ `Event.venue`, and `Event.seats` ↔ `Seat.event`, with `Event.seats` ordered by
`Seat.id`. Consider `lazy="raise"` on them: a relationship you forgot to load then fails with a clear error.

## The rules the tests check

1. **The engine lives in the lifespan.** Create it on startup from `settings.database_url` and keep it on
   `app.state.engine`, with the session factory on `app.state.sessionmaker`. On shutdown, `await engine.dispose()`:
   after shutdown, no connection to the database may stay open.
2. **One session per request, always closed.** After every request (also a 404 or a 409) the pool has 0
   connections checked out. Never share one session between requests.
3. **No lazy loading.** In async code, reading a relationship that isn't loaded raises `MissingGreenlet`.
   Every event the services return has `venue` and `seats` loaded (`selectinload`, `joinedload`), so FastAPI can
   build `EventOut` and the caller can read them after the session is closed. Objects must also stay readable after
   `commit()` (see `make_sessionmaker`).
4. **No N+1 queries.** `GET /events` runs the same number of queries (at most 3) for 2 events and for 8.
   `GET /events/{id}` runs at most 3. Booking 10 seats runs as many queries as booking 1.
5. **All or nothing.** `create_event` saves the event and its seats in one transaction: duplicate labels or too many
   seats leave nothing behind. A booking with one unknown or taken seat books none of its seats.
6. **The database decides races.** Ten people booking the same seat at the same moment: exactly one 201, nine 409.
   Six requests creating the same venue name at once: one 201 and five 409, never a 500. Lock the rows you are
   about to change (`SELECT ... FOR UPDATE`), and turn the UNIQUE constraint's `IntegrityError` into a 409.

## Errors

Raise the errors in `app/core/errors.py`; the handler turns them into `{"error": {"code", "message"}}`.

| When | Error | Status |
|---|---|---|
| unknown venue / event / seat | `NotFoundError("Venue 7 not found")`, `"Event 7 not found"`, `"Seat Z9 not found"` | 404 |
| venue name exists | `ConflictError("venue_exists", ...)` | 409 |
| more seats than capacity | `ConflictError("capacity_exceeded", ...)` | 409 |
| two seats with one label | `ConflictError("duplicate_seat", ...)` | 409 |
| a seat is already booked | `ConflictError("seat_taken", ...)` | 409 |

`book_seats` returns the booked seats ordered by id, so the response lists the labels in that order.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-tickets-db
uv run ruff check tasks/fastapi-tickets-db
```

To see the SQL your code sends, run the tests with `DB_ECHO=1` (macOS and Linux:
`DB_ECHO=1 uv run task fastapi-tickets-db`): pytest shows the statements of each failing test. A query-count
failure also lists the statements it counted. The tables come from `Base.metadata.create_all` in the tests; the
next task, `fastapi-alembic-migrations`, manages them with Alembic.
