"""Event logic. Every event this module returns has `venue` and `seats` loaded, so the caller can
read them after the session is closed and FastAPI can build `EventOut` without lazy IO.

TODO 7: `list_events` returns all events ordered by (starts_at, id), in a fixed number of queries
however many events there are.
TODO 8: `get_event` returns one event or raises NotFoundError(f"Event {event_id} not found").
TODO 9: `create_event` saves an event and its seats in ONE transaction:
  - unknown venue: NotFoundError(f"Venue {venue_id} not found");
  - more seats than the venue's capacity: ConflictError("capacity_exceeded", ...);
  - two seats with the same label: ConflictError("duplicate_seat", ...), and nothing is saved, not
    even the event.
"""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event
from app.schemas.event import EventCreate


async def list_events(session: AsyncSession) -> Sequence[Event]:
    raise NotImplementedError("TODO 7")


async def get_event(session: AsyncSession, event_id: int) -> Event:
    raise NotImplementedError("TODO 8")


async def create_event(session: AsyncSession, data: EventCreate) -> Event:
    raise NotImplementedError("TODO 9")
