"""Events: drafts that only their organiser sees, published events that everyone sees.

Every query an organiser runs is scoped to their own rows: an event belongs to an organiser
through its venue, so "my event" is `events JOIN venues WHERE venues.organiser_id = me`. Another
organiser's event is "not found", the same answer as an id that doesn't exist (no IDOR leak).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from app.core.cursor import BadCursor, decode_cursor, encode_cursor
from app.core.errors import ConflictError, NotFoundError, RuleError
from app.models import Event, User, Venue
from app.schemas.events import EventIn, EventPatch


def _not_found(event_id: uuid.UUID) -> NotFoundError:
    return NotFoundError(f"Event {event_id} not found")


def _with_venue() -> Select[Event]:
    return select(Event).join(Event.venue).options(contains_eager(Event.venue))


async def lock_own_event(session: AsyncSession, owner: User, event_id: uuid.UUID) -> Event:
    """The owner's event, locked until the transaction ends (call it inside session.begin())."""
    event = await session.scalar(
        _with_venue()
        .where(Event.id == event_id, Venue.organiser_id == owner.id)
        .with_for_update(of=Event)
    )
    if event is None:
        raise _not_found(event_id)
    return event


async def get_visible_event(session: AsyncSession, event_id: uuid.UUID, user: User | None) -> Event:
    """Published and cancelled events for everyone; a draft only for its organiser."""
    event = await session.scalar(_with_venue().where(Event.id == event_id))
    if event is None or (
        event.status == "draft" and (user is None or event.venue.organiser_id != user.id)
    ):
        raise _not_found(event_id)
    return event


async def create_event(session: AsyncSession, owner: User, data: EventIn) -> Event:
    async with session.begin():
        venue = await session.scalar(
            select(Venue).where(Venue.id == data.venue_id, Venue.organiser_id == owner.id)
        )
        if venue is None:
            raise NotFoundError(f"Venue {data.venue_id} not found")
        event = Event(venue=venue, title=data.title.strip(), starts_at=data.starts_at)
        event.status = "draft"
        session.add(event)
    return event


async def update_event(
    session: AsyncSession, owner: User, event_id: uuid.UUID, patch: EventPatch
) -> Event:
    async with session.begin():
        event = await lock_own_event(session, owner, event_id)
        if event.status != "draft":
            raise ConflictError("Only a draft can be changed", slug="not-a-draft")
        if patch.title is not None:
            event.title = patch.title.strip()
        if patch.starts_at is not None:
            event.starts_at = patch.starts_at
    return event


async def publish_event(session: AsyncSession, owner: User, event_id: uuid.UUID) -> Event:
    async with session.begin():
        event = await lock_own_event(session, owner, event_id)
        if event.status != "draft":
            raise ConflictError("Only a draft can be published", slug="not-a-draft")
        if event.starts_at <= datetime.now(UTC):
            raise RuleError("An event must start in the future to be published", slug="in-past")
        event.status = "published"
    return event


async def cancel_event(session: AsyncSession, owner: User, event_id: uuid.UUID) -> Event:
    async with session.begin():
        event = await lock_own_event(session, owner, event_id)
        if event.status == "cancelled":
            raise ConflictError("The event is already cancelled", slug="already-cancelled")
        event.status = "cancelled"
    return event


async def list_public_events(
    session: AsyncSession, limit: int, cursor: str | None
) -> tuple[list[Event], str | None]:
    """Published, upcoming events by (starts_at, id): keyset pagination.

    The next page starts strictly after the last row's (starts_at, id), so rows inserted or removed
    before that point never shift the pages (OFFSET would skip or repeat rows). `id` breaks ties
    between events that start at the same moment. One query: the venue comes in the same JOIN.
    """
    query = (
        _with_venue()
        .where(Event.status == "published", Event.starts_at > func.now())
        .order_by(Event.starts_at, Event.id)
        .limit(limit + 1)
    )
    if cursor is not None:
        starts_at, last_id = decode_cursor(cursor, 2)
        try:
            key = (datetime.fromisoformat(starts_at), uuid.UUID(last_id))
        except (TypeError, ValueError):
            raise BadCursor("The cursor is not valid") from None
        query = query.where(tuple_(Event.starts_at, Event.id) > key)
    rows = list((await session.scalars(query)).all())
    await session.commit()
    page, more = rows[:limit], len(rows) > limit
    next_cursor = (
        encode_cursor([page[-1].starts_at.isoformat(), str(page[-1].id)]) if more else None
    )
    return page, next_cursor
