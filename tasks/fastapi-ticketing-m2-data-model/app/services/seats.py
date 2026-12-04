"""Seats: created in bulk by the organiser of a draft, listed with their availability."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.schemas.seats import SeatOut, SeatsIn


async def create_seats(
    session: AsyncSession, owner: User, event_id: uuid.UUID, data: SeatsIn
) -> list[Any]:
    """TODO: every seat of every section (each row gets numbers 1..seatsPerRow at the section's
    price), in one transaction: all of them or none. Only the owner of a draft (not theirs:
    NotFoundError; not a draft: ConflictError). A seat that exists already, or twice in the body,
    is a ConflictError (let the UNIQUE constraint decide)."""
    raise NotImplementedError


async def list_seats(
    session: AsyncSession, event_id: uuid.UUID, user: User | None, limit: int, cursor: str | None
) -> tuple[list[SeatOut], str | None]:
    """TODO: the seats of an event the caller may see (get_visible_event), ordered by (section, row,
    number), keyset-paginated like the event list. Every seat is "available" for now (milestone 4
    adds holds and sales)."""
    raise NotImplementedError
