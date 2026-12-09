from fastapi import APIRouter

from app.deps import SessionDep
from app.schemas.booking import BookingCreate, BookingOut
from app.services import bookings as service

router = APIRouter(prefix="/events/{event_id}/bookings", tags=["bookings"])


@router.post("", response_model=BookingOut, status_code=201)
async def book_seats(event_id: int, body: BookingCreate, session: SessionDep):
    seats = await service.book_seats(session, event_id, body.labels, body.customer)
    return BookingOut(event_id=event_id, customer=body.customer, labels=[s.label for s in seats])
