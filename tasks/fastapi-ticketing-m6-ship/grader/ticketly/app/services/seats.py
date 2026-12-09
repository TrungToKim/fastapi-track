"""Seats: created in bulk by the organiser of a draft, listed with their availability.

A seat is `sold` when it has an order item, `held` when it is in a hold that hasn't expired, and
`available` otherwise. Who holds it is never shown.
"""

import uuid

from sqlalchemy import insert, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cursor import BadCursor, decode_cursor, encode_cursor
from app.core.errors import ConflictError
from app.models import Seat, User
from app.schemas.seats import SeatOut, SeatsIn, SeatStatus
from app.services.events import get_visible_event, lock_own_event
from app.services.holds import live_hold_exists, sold_exists


async def create_seats(
    session: AsyncSession, owner: User, event_id: uuid.UUID, data: SeatsIn
) -> list[Seat]:
    """Every seat of every section, or none: one transaction, one INSERT."""
    rows = [
        {
            "event_id": event_id,
            "section": section.name.strip(),
            "row": row,
            "number": number,
            "price_cents": section.price_cents,
        }
        for section in data.sections
        for row in section.rows
        for number in range(1, section.seats_per_row + 1)
    ]
    try:
        async with session.begin():
            # The lock also stops a publish from slipping in between the check and the insert.
            event = await lock_own_event(session, owner, event_id)
            if event.status != "draft":
                raise ConflictError("Seats can only be added to a draft", slug="not-a-draft")
            seats = (await session.scalars(insert(Seat).returning(Seat), rows)).all()
    except IntegrityError:
        # UNIQUE (event_id, section, row, number): a seat that exists already, or twice in the body.
        raise ConflictError("Some of these seats exist already", slug="seat-exists") from None
    return sorted(seats, key=lambda s: (s.section, s.row, s.number))


async def list_seats(
    session: AsyncSession, event_id: uuid.UUID, user: User | None, limit: int, cursor: str | None
) -> tuple[list[SeatOut], str | None]:
    """The seats of a visible event by (section, row, number), keyset-paginated."""
    await get_visible_event(session, event_id, user)
    query = (
        select(Seat, sold_exists(Seat.id).label("sold"), live_hold_exists(Seat.id).label("held"))
        .where(Seat.event_id == event_id)
        .order_by(Seat.section, Seat.row, Seat.number)
        .limit(limit + 1)
    )
    if cursor is not None:
        section, row, number = decode_cursor(cursor, 3)
        if not (isinstance(section, str) and isinstance(row, str) and isinstance(number, int)):
            raise BadCursor("The cursor is not valid")
        query = query.where(tuple_(Seat.section, Seat.row, Seat.number) > (section, row, number))
    rows = list((await session.execute(query)).all())
    await session.commit()
    page, more = rows[:limit], len(rows) > limit
    items = []
    for seat, sold, held in page:
        status: SeatStatus = "sold" if sold else "held" if held else "available"
        items.append(
            SeatOut(
                id=seat.id,
                section=seat.section,
                row=seat.row,
                number=seat.number,
                price_cents=seat.price_cents,
                status=status,
            )
        )
    last = page[-1][0] if page else None
    next_cursor = encode_cursor([last.section, last.row, last.number]) if more and last else None
    return items, next_cursor
