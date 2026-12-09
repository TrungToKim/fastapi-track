"""Venue logic.

TODO 5: `list_venues` returns every venue ordered by id.
TODO 6: `create_venue` saves a venue and returns it. A name that already exists raises
ConflictError("venue_exists", ...). Let the UNIQUE constraint decide: two requests can arrive at the
same moment, so a "SELECT first" check alone is not enough.
"""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Venue
from app.schemas.venue import VenueCreate


async def list_venues(session: AsyncSession) -> Sequence[Venue]:
    raise NotImplementedError("TODO 5")


async def create_venue(session: AsyncSession, data: VenueCreate) -> Venue:
    raise NotImplementedError("TODO 6")
