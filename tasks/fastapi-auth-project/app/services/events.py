"""Event logic (from fastapi-tickets-db). You don't need to change this file.

Every event this module returns has `venue` and `seats` loaded.
"""

from collections.abc import Sequence

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.models import Event, Seat, Venue
from app.schemas.event import EventCreate, SalesOut


def _events_with_details() -> Select[tuple[Event]]:
    # joinedload for the many-to-one venue (one JOIN, no duplicate rows); selectinload for the seats
    # collection (one extra SELECT ... WHERE event_id IN (...) for all events at once).
    return select(Event).options(joinedload(Event.venue), selectinload(Event.seats))


async def list_events(session: AsyncSession) -> Sequence[Event]:
    stmt = _events_with_details().order_by(Event.starts_at, Event.id)
    return (await session.scalars(stmt)).all()


async def get_event(session: AsyncSession, event_id: int) -> Event:
    event = await session.scalar(_events_with_details().where(Event.id == event_id))
    if event is None:
        raise NotFoundError(f"Event {event_id} not found")
    return event


async def create_event(session: AsyncSession, data: EventCreate, organiser_id: int) -> Event:
    try:
        async with session.begin():  # one transaction: the event and all its seats, or nothing
            venue = await session.get(Venue, data.venue_id)
            if venue is None:
                raise NotFoundError(f"Venue {data.venue_id} not found")
            if len(data.seats) > venue.capacity:
                raise ConflictError(
                    "capacity_exceeded",
                    f"{len(data.seats)} seats don't fit in a venue for {venue.capacity}",
                )
            event = Event(
                title=data.title,
                starts_at=data.starts_at,
                venue=venue,
                organiser_id=organiser_id,
                seats=[Seat(label=s.label, price_cents=s.price_cents) for s in data.seats],
            )
            session.add(event)
    except IntegrityError:
        raise ConflictError("duplicate_seat", "Seat labels must be unique in an event") from None
    # venue and seats were set on the object, and expire_on_commit=False keeps them loaded.
    return event


async def sales(session: AsyncSession, event_id: int, organiser_id: int) -> SalesOut:
    """The sales of one event, for its own organiser only (403 not_owner for anyone else)."""
    event = await get_event(session, event_id)
    if event.organiser_id != organiser_id:
        raise ForbiddenError("not_owner", "This is another organiser's event")
    sold = [seat for seat in event.seats if seat.booked_by_id is not None]
    return SalesOut(
        event_id=event_id,
        seats_sold=len(sold),
        revenue_cents=sum(seat.price_cents for seat in sold),
    )
