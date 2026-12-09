"""Holds: a buyer claims seats for HOLD_MINUTES, all of them or none.

Never oversell. Two buyers who ask for the same seat at the same moment must not both get it:
lock the seats (SELECT ... FOR UPDATE, in id order so two holds can't deadlock) before you check
them, or write the hold with conditional statements whose row counts you check. A UNIQUE
constraint is the backstop that makes even a bug unable to give a seat to two people.

Lazy expiry: there is no job that ends holds. A hold whose expires_at has passed is ignored when
seats are shown, and its seats are freed by the next write that wants them.

A released or checked-out hold keeps its row with that state (released, used), so a late request
can be told what happened (409 hold-released, hold-used); its seats are free or sold.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import User


async def create_hold(
    session: AsyncSession,
    settings: Settings,
    buyer: User,
    event_id: uuid.UUID,
    seat_ids: list[str],
) -> tuple[Any, list[uuid.UUID]]:
    """TODO: hold these seats for `settings.hold_minutes`. Returns (the hold, with `id` and
    `expires_at`; its seat ids, sorted).
    - The event: not found or a draft: NotFoundError; cancelled or started: ConflictError.
    - A seat id that isn't a seat of this event (another event's, or a string that can't be
      an id at all: ids are opaque to clients): RuleError(..., slug="seat-not-in-event"), 422,
      nothing held.
    - Any seat in a live hold (anyone's, the buyer's too) or sold: ConflictError, nothing held.
    - Seats of expired holds are free."""
    raise NotImplementedError


async def release_hold(session: AsyncSession, buyer: User, hold_id: uuid.UUID) -> None:
    """TODO: release the buyer's hold (live or expired): keep the row, mark it released, free
    its seats. Not theirs, or never existed: NotFoundError. Released already: ConflictError
    `hold-released`; checked out: ConflictError `hold-used`."""
    raise NotImplementedError
