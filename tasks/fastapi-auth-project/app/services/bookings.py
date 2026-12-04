"""Booking logic (from fastapi-tickets-db). You don't need to change this file."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.models import Event, Seat


async def book_seats(
    session: AsyncSession, event_id: int, labels: list[str], user_id: int
) -> Sequence[Seat]:
    wanted = set(labels)
    # Raising inside the block rolls the whole transaction back: no seat of this request stays
    # booked.
    async with session.begin():
        if await session.get(Event, event_id) is None:
            raise NotFoundError(f"Event {event_id} not found")
        # One query for all labels. FOR UPDATE locks the rows until commit, so a second request for
        # the same seat waits here and then sees booked_by set. ORDER BY id: every request locks in
        # the same order, which avoids deadlocks between overlapping bookings.
        stmt = (
            select(Seat)
            .where(Seat.event_id == event_id, Seat.label.in_(wanted))
            .order_by(Seat.id)
            .with_for_update()
        )
        seats = (await session.scalars(stmt)).all()
        missing = sorted(wanted - {seat.label for seat in seats})
        if missing:
            raise NotFoundError(f"Seat {missing[0]} not found")
        taken = [seat.label for seat in seats if seat.booked_by_id is not None]
        if taken:
            raise ConflictError("seat_taken", f"Already booked: {', '.join(taken)}")
        for seat in seats:
            seat.booked_by_id = user_id
    return seats


async def my_bookings(session: AsyncSession, user_id: int) -> Sequence[Seat]:
    stmt = select(Seat).where(Seat.booked_by_id == user_id).order_by(Seat.event_id, Seat.id)
    return (await session.scalars(stmt)).all()
