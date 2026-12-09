"""Booking routes. TODO 4: the scopes in the README's table."""

from typing import Annotated

from fastapi import APIRouter, Security

from app.deps import Principal, SessionDep, get_current_user
from app.schemas.booking import BookingCreate, BookingOut, MyBooking
from app.services import bookings as service

router = APIRouter(tags=["bookings"])


@router.post("/events/{event_id}/bookings", response_model=BookingOut, status_code=201)
async def book_seats(
    event_id: int,
    body: BookingCreate,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    seats = await service.book_seats(session, event_id, body.labels, principal.user.id)
    return BookingOut(event_id=event_id, labels=[s.label for s in seats])


@router.get("/me/bookings", response_model=list[MyBooking])
async def my_bookings(
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    seats = await service.my_bookings(session, principal.user.id)
    return [MyBooking(event_id=s.event_id, label=s.label) for s in seats]
