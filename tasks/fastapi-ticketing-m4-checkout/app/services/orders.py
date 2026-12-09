"""Checkout (hold -> paid order) with an Idempotency-Key, and reading your orders.

Idempotency: the first request with a key creates the order and stores the key and a hash of the
body with it. A retry with the same key and body gets the same order back (the same response);
the same key with another body is a client bug (422). Two requests with one key at the same
moment must also end with one order and the same response for both.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.schemas.orders import OrderOut


async def checkout(session: AsyncSession, buyer: User, hold_id: str, key: str) -> OrderOut:
    """TODO: one transaction:
    - an order of this buyer with this key exists: the same body (hold id) replays it; another
      body is RuleError (422);
    - else the buyer's hold (not theirs, never existed, or an id that can't be one:
      NotFoundError), locked; released: ConflictError `hold-released`; checked out already (with
      another key): ConflictError `hold-used`; then its seats, locked; the event still on sale
      (`not-on-sale`); and only then the expiry (`hold-expired`), checked after the locks: a
      checkout that waited past it must not sell seats a newer hold owns now;
    - an order with status "paid", total_cents the sum of the seats' prices from the database,
      one order item per seat at its price, and the hold marked used (its seats are sold now).
    Concurrent checkouts of one hold sell it once; concurrent requests with one key make one
    order and both get it."""
    raise NotImplementedError


async def get_order(session: AsyncSession, buyer: User, order_id: uuid.UUID) -> OrderOut:
    """TODO: the buyer's order with its tickets; someone else's is NotFoundError."""
    raise NotImplementedError


async def list_orders(
    session: AsyncSession, buyer: User, limit: int, cursor: str | None
) -> tuple[list[OrderOut], str | None]:
    """TODO: the buyer's orders, newest first, keyset-paginated by (created_at, id); the tickets of
    a page in one query, not one per order."""
    raise NotImplementedError
