"""Venue logic (from fastapi-tickets-db). You don't need to change this file."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError
from app.models import Venue
from app.schemas.venue import VenueCreate


async def list_venues(session: AsyncSession) -> Sequence[Venue]:
    return (await session.scalars(select(Venue).order_by(Venue.id))).all()


async def create_venue(session: AsyncSession, data: VenueCreate) -> Venue:
    venue = Venue(**data.model_dump())
    try:
        async with session.begin():  # commits at the end of the block, rolls back if it raises
            session.add(venue)
    except IntegrityError:
        # The UNIQUE constraint decides, so two requests at the same moment can't both win.
        raise ConflictError("venue_exists", f"A venue named {data.name!r} already exists") from None
    return venue
