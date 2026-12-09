"""Booking logic.

TODO 10: `book_seats` books every label for `customer`, or none of them:
  - unknown event: NotFoundError(f"Event {event_id} not found");
  - a label the event doesn't have: NotFoundError(f"Seat {label} not found");
  - a seat someone already booked: ConflictError("seat_taken", ...). When it fails, no seat of the
    request stays booked. Two requests for the same seat at the same moment: exactly one wins. Use
    the same number of queries for 1 label as for 10. Returns the booked seats ordered by id.
"""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Seat


async def book_seats(
    session: AsyncSession, event_id: int, labels: list[str], customer: str
) -> Sequence[Seat]:
    raise NotImplementedError("TODO 10")
