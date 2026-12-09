# Task: fastapi-ticketing-m4-checkout

Ticketly, milestone 4: selling seats. Buyers hold seats for ten minutes, all of them or none, and check out with an
`Idempotency-Key`. The rule above all: **never oversell**. The tests race real concurrent requests on real
PostgreSQL: ten buyers for the same seats, overlapping holds, six checkouts of one hold, six retries with one key,
an expired hold against a new buyer. Exactly one winner every time.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The races need a real server:
each request has its own connection, and they all start at the same moment. Some races start your app twice
(`python -m app`, like two workers) and split the requests between them: a lock in one process's memory doesn't
reach the other, only the database decides.

## What you get

Milestone 3's reference solution, plus:

- `app/core/config.py`: `HOLD_MINUTES` (10).
- `app/deps.py`: `Buyer` (403 unless the user's role is buyer).
- `app/schemas/orders.py` and `app/routers/orders.py`: the routes, written. They call your services.
- **Your files:** the checkout tables in `app/models.py` and a migration (`0003`), `app/services/holds.py`,
  `app/services/orders.py`, and the seat status in `app/services/seats.py`.

## Routes

| Route | Who | Answer |
|---|---|---|
| `POST /events/{id}/holds` `{seatIds}` | buyer | 201 `{id, eventId, seatIds, expiresAt}`; any seat held or sold: 409 `seats-taken` and nothing held; a seat id that isn't a seat of this event (another event's, or not an id at all): 422 `seat-not-in-event`; a draft: 404; cancelled or started: 409 `not-on-sale`; 1 to 10 distinct seats (else 400) |
| `DELETE /holds/{id}` | the hold's buyer | 204; anyone else's or never existed: 404; released already: 409 `hold-released`; checked out: 409 `hold-used` |
| `POST /checkout` `{holdId}` with `Idempotency-Key` | buyer | 201 the order; see below |
| `GET /orders?limit=&cursor=` | buyer | your orders, newest first: `{items, nextCursor}` |
| `GET /orders/{id}` | the order's buyer | 200; anyone else's: 404 |
| `GET /events/{id}/seats` | as before | each seat's `status`: `available`, `held` or `sold`, never who holds it |

An order is `{id, eventId, status: "paid", totalCents, tickets: [{id, seatId, section, row, number, priceCents}],
createdAt}`. There is no payment step in the MVP: a checkout is paid at once.

## The checkout tables

- `holds`: `id`, the buyer, the event, a `status` (`active`, `released` or `used`, a CHECK), `expires_at`
  (timestamptz; now + `HOLD_MINUTES`). A released or checked-out hold keeps its row, so a late request can be told what
  happened. The seats of an active hold are yours to store (a join table works well). A seat has at most one live
  hold or one sale.
- `orders`: `buyer_id`, `event_id`, `idempotency_key`, `request_hash`, `status` (only `paid`), `total_cents`
  (integer ≥ 0), `created_at`. UNIQUE (`buyer_id`, `idempotency_key`): keys are per buyer.
- `order_items` (or `tickets`): `order_id`, `seat_id`, `price_cents` (≥ 0). UNIQUE (`seat_id`): a seat is sold once,
  ever, whatever the code above it does.

## Build

1. **Holds, all or nothing** (`holds.py`). In one transaction: the event must be on sale; lock the seats (`SELECT ...
   FOR UPDATE ... ORDER BY id`, so two holds always lock in the same order and can't deadlock) **before** you check
   them; any seat in a live hold (anyone's, the buyer's own too) or sold is a 409 and nothing is written. Or use
   conditional writes and check how many rows they touched. Checking first and locking after is the classic race:
   the test sends ten buyers at once, three rounds.
2. **Lazy expiry.** No background job: a hold whose `expires_at` has passed is ignored by the seat map, and the next
   hold that wants its seats frees them. Checking out an expired hold is 409. (Jobs come in the scale phase.)
3. **Checkout** (`orders.py`). One transaction: lock the buyer's hold (someone else's, never existed, or an id that
   can't be one: 404); a released hold is 409 `hold-released`, one checked out already (with another key) 409
   `hold-used`; lock its seats **and its seat rows** (a new hold that frees them after expiry must wait for you, or
   you see them gone), check the event is still on sale, and only then check the expiry (409 `hold-expired`) with the
   clock as it is now: the locks may have taken a while. Then write an order with `total_cents` = the sum of the
   seats' prices **from the database** (a `totalCents` in the request is ignored), one order item per seat at its
   price, and mark the hold used. Six checkouts of one hold with different keys at once: one 201, the others 409
   `hold-used`, never a 500.
4. **Idempotency.** `Idempotency-Key` is required (1 to 255 visible ASCII characters, else 400); the header is an IETF
   draft ("The Idempotency-Key HTTP Header Field"), used by payment APIs such as Stripe's. Store the key and a hash
   of the body with the order. The same key and body again: the same response (status and body) with no new order.
   The same key with another body: 422. Another buyer's same key: their own new order, never yours. Two requests
   with one key **at the same moment**: both must get the one order. Serialise them per (buyer, key), for example
   with `pg_advisory_xact_lock(hashtextextended(buyer || ':' || key, 0))` at the start of the transaction, or catch
   the unique violation and read the winner's order.
5. **Seat status** (`seats.py`). `sold` when the seat has an order item, `held` when it is in a hold that hasn't
   expired, else `available`, in the same query as the seats.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-ticketing-m4-checkout
uv run ruff check tasks/fastapi-ticketing-m4-checkout
uv run mypy tasks/fastapi-ticketing-m4-checkout/app
```

`uv run pytest tasks/fastapi-ticketing-m4-checkout -k races` runs the races alone. Run them a few times: a race
that passes once may still be there. The earlier milestones' tests are here too. You may carry on in your own code
instead of this starter: copy your `app/` and `migrations/` here, keeping this folder's tests, `conftest.py`,
`fake_github.py` and the files listed under "What you get".
