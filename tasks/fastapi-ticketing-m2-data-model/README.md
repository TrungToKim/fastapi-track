# Task: fastapi-ticketing-m2-data-model

Ticketly, milestone 2: the catalogue. Users, venues, events and seats in PostgreSQL, built by Alembic migrations
with the rules in the database; the organiser routes with ownership and draft visibility; a public event list with
keyset pagination that stays stable while events are added, in a fixed number of queries.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests build their database
with **your migrations** (`alembic upgrade head`), empty every table before each test, and write bad rows with
plain SQL to check that the database itself refuses them.

## What you get

Milestone 1's reference solution, plus:

- `app/core/security.py` and `app/deps.py`: access tokens (HS256 JWTs with `sub`, `iss`, `aud`, `iat`, `exp`) and the
  dependencies `CurrentUser` (401 without a valid token), `OptionalUser` (None without a token) and `Organiser`
  (403 unless the user's role, read from the database, is organiser). Milestone 3 adds sign-up and login; until
  then the tests make users with SQL and sign their own tokens with `JWT_SECRET`.
- `app/schemas/`: the request and response models. `CamelModel` uses `alias_generator=to_camel`, so JSON is
  camelCase (`startsAt`, `priceCents`, `nextCursor`) while Python stays snake_case. `Page` is a list:
  `{"items": [...], "nextCursor": "..." | null}`.
- `app/core/cursor.py`: opaque cursors (`encode_cursor`, `decode_cursor`; a bad cursor is a 400).
- `app/routers/venues.py` and `app/routers/events.py`: the routes, written. They call your services.
- `app/models.py`: `Base` and the `User` model.
- **Your files:** the models `Venue`, `Event` and `Seat` in `app/models.py`, a migration in `migrations/versions/`
  that creates all four tables, and `app/services/venues.py`, `events.py` and `seats.py`.

## The schema

Every id is a UUID made by the database (`server_default=gen_random_uuid()`), so rows inserted with plain SQL get
one; the API sends ids as strings. The tests use these table and column names.

| Table | Columns and rules |
|---|---|
| `users` | `email` NOT NULL, unique whatever its case; `password_hash` (NULL for provider-only accounts); `role` NOT NULL, `buyer` or `organiser`; `email_verified` boolean NOT NULL DEFAULT false; `created_at` |
| `venues` | `organiser_id` NOT NULL references `users`; `name`, `city` NOT NULL |
| `events` | `venue_id` NOT NULL references `venues`; `title` NOT NULL; `starts_at` timestamptz NOT NULL; `status` NOT NULL, `draft`, `published` or `cancelled` (default `draft`) |
| `seats` | `event_id` NOT NULL references `events`; `section`, `row`, `number` (> 0) NOT NULL, unique together per event; `price_cents` integer NOT NULL, ≥ 0 |

Money is integer cents, times are `timestamptz` in UTC. An event belongs to an organiser through its venue. Write the
migration by hand or with `alembic revision --autogenerate` and review it (autogenerate misses CHECKs and
expression indexes); its `downgrade()` must drop everything again:

```
uv run alembic -c tasks/fastapi-ticketing-m2-data-model/alembic.ini revision -m "catalog"
uv run alembic -c tasks/fastapi-ticketing-m2-data-model/alembic.ini upgrade head
```

## Routes

| Route | Who | Answer |
|---|---|---|
| `POST /venues` `{name, city}` | organiser | 201 `{id, organiserId, name, city}` |
| `GET /venues/{id}` | anyone | 200 the venue; 404 |
| `POST /events` `{venueId, title, startsAt}` | organiser, own venue | 201 the event (`draft`); another organiser's venue is 404 |
| `GET /events/{id}` | anyone; a draft only its organiser | 200 `{id, title, startsAt, status, venue: {id, name, city}}`; 404 |
| `PATCH /events/{id}` `{title?, startsAt?}` | the organiser | 200; only a draft (409); `null`, or any other field (`venueId`), is 400 |
| `POST /events/{id}/publish` | the organiser | 200; not a draft 409; `startsAt` not in the future 422 |
| `POST /events/{id}/cancel` | the organiser | 200; already cancelled 409 |
| `GET /events?limit=&cursor=` | anyone | published events that haven't started, by `(startsAt, id)`: `{items, nextCursor}` |
| `POST /events/{id}/seats` `{sections: [{name, rows, seatsPerRow, priceCents}]}` | the organiser of a draft | 201 `{items: [seat]}`: every row of a section gets seats 1..seatsPerRow at its price; all or nothing; a seat that exists is 409 |
| `GET /events/{id}/seats?limit=&cursor=` | as `GET /events/{id}` | `{items: [{id, section, row, number, priceCents, status}], nextCursor}`; `status` is `available` until milestone 4 |

Another organiser's event is 404 on every route, never 403: the answer must not tell a stranger which ids exist.
Ids are opaque strings to clients: an id in the URL that can't be parsed is a 404 `not-found` too, not a 400.

## Build

1. **Models and migration.** As in the table. Put each rule in the database: a UNIQUE index on `lower(email)` (or
   citext), CHECKs for the role, the status, `number > 0` and `price_cents >= 0`, NOT NULLs, foreign keys, and
   `UNIQUE (event_id, section, row, number)`.
2. **Venues and events** (`app/services/venues.py`, `events.py`). Scope every organiser query to their own rows
   (`events JOIN venues WHERE venues.organiser_id = :me`). Lock the event row (`SELECT ... FOR UPDATE`) before you
   change it, so a publish and an edit can't interleave. Open one transaction per write:
   `async with session.begin():`.
3. **Seats** (`app/services/seats.py`). One transaction and one multi-row INSERT for the whole request. Let the
   UNIQUE constraint find duplicates and turn its `IntegrityError` into a 409.
4. **The public list.** Keyset pagination: `WHERE (starts_at, id) > (:last_starts_at, :last_id) ORDER BY starts_at,
   id LIMIT :limit + 1`. With OFFSET, an event added before the cursor or removed from an earlier page shifts every
   later page; the tests do both between two pages. Events that start at the same moment are ordered by id. The
   venue of each event comes in the same query (a JOIN) or one more: the test counts the queries for 2 and for 8
   events, and they must be equal (at most 3).

## Check your work

```
docker compose up -d --wait
uv run task fastapi-ticketing-m2-data-model
uv run ruff check tasks/fastapi-ticketing-m2-data-model
uv run mypy tasks/fastapi-ticketing-m2-data-model/app
```

The milestone 1 tests are here too, so the foundation keeps working. You may carry on in your own code instead of
this starter: copy your `app/` and `migrations/` here, keeping this folder's tests, `conftest.py` and the files listed
under "What you get".
