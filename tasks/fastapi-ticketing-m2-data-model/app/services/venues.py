import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.schemas.venues import VenueIn


async def create_venue(session: AsyncSession, owner: User, data: VenueIn) -> Any:
    """TODO: insert a venue owned by `owner` (names trimmed) and return it."""
    raise NotImplementedError


async def get_venue(session: AsyncSession, venue_id: uuid.UUID) -> Any:
    """TODO: the venue, or NotFoundError (404). Venues are public."""
    raise NotImplementedError
