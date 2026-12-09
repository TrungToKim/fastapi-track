"""Events, bookings and sales. You don't need to change this file.

Scopes say what a token may do in general ("change events"); ownership says which rows ("only
your own events"). These functions check ownership; your routes check the scopes.
"""

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ForbiddenError, NotFoundError
from app.models import Booking, Event, User
from app.schemas.api import BookingIn, EventIn, SalesOut


async def list_events(session: AsyncSession) -> Sequence[Event]:
    return (await session.scalars(select(Event).order_by(Event.starts_at, Event.id))).all()


async def get_event(session: AsyncSession, event_id: int) -> Event:
    event = await session.get(Event, event_id)
    if event is None:
        raise NotFoundError(f"Event {event_id} not found")
    return event


def _check_owner(event: Event, user: User) -> None:
    if event.organiser_id != user.id:
        raise ForbiddenError("not_owner", "This is another organiser's event")


async def create_event(session: AsyncSession, user: User, data: EventIn) -> Event:
    event = Event(organiser_id=user.id, **data.model_dump())
    session.add(event)
    await session.commit()
    return event


async def delete_event(session: AsyncSession, user: User, event_id: int) -> None:
    event = await get_event(session, event_id)
    _check_owner(event, user)
    await session.delete(event)
    await session.commit()


async def sales(session: AsyncSession, user: User, event_id: int) -> SalesOut:
    event = await get_event(session, event_id)
    _check_owner(event, user)
    count, sold = (
        await session.execute(
            select(func.count(Booking.id), func.coalesce(func.sum(Booking.quantity), 0)).where(
                Booking.event_id == event_id
            )
        )
    ).one()
    return SalesOut(event_id=event_id, bookings=count, seats_sold=sold)


async def book(session: AsyncSession, user: User, event_id: int, data: BookingIn) -> Booking:
    await get_event(session, event_id)
    booking = Booking(event_id=event_id, user_id=user.id, quantity=data.quantity)
    session.add(booking)
    await session.commit()
    return booking


async def my_bookings(session: AsyncSession, user: User) -> Sequence[Booking]:
    stmt = select(Booking).where(Booking.user_id == user.id).order_by(Booking.id)
    return (await session.scalars(stmt)).all()
