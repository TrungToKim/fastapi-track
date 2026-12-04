"""Events: drafts that only their organiser sees, published events that everyone sees.

Every query an organiser runs is scoped to their own rows: an event belongs to an organiser
through its venue, so "my event" is `events JOIN venues WHERE venues.organiser_id = me`. Another
organiser's event is "not found", the same answer as an id that doesn't exist (no IDOR leak).

Each function that writes opens its own transaction: `async with session.begin(): ...`.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.schemas.events import EventIn, EventPatch


async def lock_own_event(session: AsyncSession, owner: User, event_id: uuid.UUID) -> Any:
    """TODO: the owner's event (with its venue loaded), locked with SELECT ... FOR UPDATE until the
    transaction ends; NotFoundError when it doesn't exist or isn't theirs. Call it inside
    `session.begin()`. (Lock only the event row: `with_for_update(of=Event)`.)"""
    raise NotImplementedError


async def get_visible_event(session: AsyncSession, event_id: uuid.UUID, user: User | None) -> Any:
    """TODO: the event with its venue. Published and cancelled events for everyone; a draft only for
    its organiser; else NotFoundError."""
    raise NotImplementedError


async def create_event(session: AsyncSession, owner: User, data: EventIn) -> Any:
    """TODO: a draft on one of the owner's venues (another organiser's venue: NotFoundError)."""
    raise NotImplementedError


async def update_event(
    session: AsyncSession, owner: User, event_id: uuid.UUID, patch: EventPatch
) -> Any:
    """TODO: change the fields that were sent. Only a draft (else ConflictError, 409)."""
    raise NotImplementedError


async def publish_event(session: AsyncSession, owner: User, event_id: uuid.UUID) -> Any:
    """TODO: draft -> published. Not a draft: ConflictError (409). starts_at not in the future:
    RuleError (422)."""
    raise NotImplementedError


async def cancel_event(session: AsyncSession, owner: User, event_id: uuid.UUID) -> Any:
    """TODO: draft or published -> cancelled. Already cancelled: ConflictError (409)."""
    raise NotImplementedError


async def list_public_events(
    session: AsyncSession, limit: int, cursor: str | None
) -> tuple[list[Any], str | None]:
    """TODO: published events that haven't started, ordered by (starts_at, id), `limit` per page,
    with their venues, in a fixed number of queries. Keyset pagination: the next page starts
    strictly after the cursor's (starts_at, id); `encode_cursor` and `decode_cursor` in
    app/core/cursor.py make the cursor opaque. Returns (events, next cursor or None)."""
    raise NotImplementedError
