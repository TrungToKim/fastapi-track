import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models import User, Venue
from app.schemas.venues import VenueIn


async def create_venue(session: AsyncSession, owner: User, data: VenueIn) -> Venue:
    venue = Venue(organiser_id=owner.id, name=data.name.strip(), city=data.city.strip())
    async with session.begin():
        session.add(venue)
    return venue


async def get_venue(session: AsyncSession, venue_id: uuid.UUID) -> Venue:
    venue = await session.get(Venue, venue_id)
    if venue is None:
        raise NotFoundError(f"Venue {venue_id} not found")
    return venue
