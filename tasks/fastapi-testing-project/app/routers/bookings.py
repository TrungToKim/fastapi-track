"""Bookings: a buyer token books tickets and reads its own bookings. You don't need to change this
file."""

from typing import Annotated

from fastapi import APIRouter, Security
from sqlalchemy import func, select

from app.core.errors import ConflictError, NotFoundError
from app.deps import Principal, SessionDep, get_current_user
from app.models import Booking, Event
from app.schemas import BookingIn, BookingOut

router = APIRouter(tags=["bookings"])


@router.post("/events/{event_id}/bookings", response_model=BookingOut, status_code=201)
async def book(
    event_id: int,
    body: BookingIn,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user, scopes=["bookings:write"])],
):
    async with session.begin():
        # FOR UPDATE: a second booking for this event waits here until this transaction ends, so
        # two requests never both see the last seats as free.
        event = await session.scalar(select(Event).where(Event.id == event_id).with_for_update())
        if event is None:
            raise NotFoundError(f"Event {event_id} not found")
        sold = await session.scalar(
            select(func.coalesce(func.sum(Booking.quantity), 0)).where(Booking.event_id == event_id)
        )
        if (sold or 0) + body.quantity > event.capacity:
            raise ConflictError("sold_out", f"Only {event.capacity - (sold or 0)} seats left")
        booking = Booking(event_id=event_id, user_id=principal.user.id, quantity=body.quantity)
        session.add(booking)
    return booking


@router.get("/bookings/{booking_id}", response_model=BookingOut)
async def get_booking(
    booking_id: int,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user, scopes=["bookings:read"])],
):
    # Another user's booking is "not found", the same as one that doesn't exist: the answer must not
    # tell a stranger which booking ids are real.
    booking = await session.scalar(
        select(Booking).where(Booking.id == booking_id, Booking.user_id == principal.user.id)
    )
    if booking is None:
        raise NotFoundError(f"Booking {booking_id} not found")
    return booking
