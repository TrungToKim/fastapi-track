"""Events: anyone can list and read them; an organiser token with events:write creates them.
You don't need to change this file."""

from datetime import UTC
from typing import Annotated

from fastapi import APIRouter, Query, Security
from sqlalchemy import func, select

from app.core.errors import NotFoundError
from app.deps import Principal, SessionDep, get_current_user
from app.models import Booking, Event
from app.schemas import EventIn, EventOut, EventPage

router = APIRouter(tags=["events"])

# Seats sold per event, as a subquery: one query for a whole page, never one per event.
_sold = (
    select(Booking.event_id, func.sum(Booking.quantity).label("sold"))
    .group_by(Booking.event_id)
    .subquery()
)
_with_sold = select(Event, func.coalesce(_sold.c.sold, 0)).outerjoin(
    _sold, _sold.c.event_id == Event.id
)


def _out(event: Event, sold: int) -> EventOut:
    return EventOut(
        id=event.id,
        organiser_id=event.organiser_id,
        title=event.title,
        starts_at=event.starts_at.astimezone(UTC),  # always UTC, as the database returns it
        capacity=event.capacity,
        price_cents=event.price_cents,
        seats_left=event.capacity - sold,
    )


@router.post("/events", response_model=EventOut, status_code=201)
async def create_event(
    body: EventIn,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user, scopes=["events:write"])],
):
    async with session.begin():
        event = Event(organiser_id=principal.user.id, **body.model_dump())
        session.add(event)
    return _out(event, 0)


@router.get("/events", response_model=EventPage)
async def list_events(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Events by id, `limit` at a time, starting after the first `offset`."""
    total = await session.scalar(select(func.count()).select_from(Event))
    rows = await session.execute(_with_sold.order_by(Event.id).offset(offset).limit(limit))
    items = [_out(event, sold) for event, sold in rows]
    return EventPage(items=items, total=total or 0, limit=limit, offset=offset)


@router.get("/events/{event_id}", response_model=EventOut)
async def get_event(event_id: int, session: SessionDep):
    row = (await session.execute(_with_sold.where(Event.id == event_id))).first()
    if row is None:
        raise NotFoundError(f"Event {event_id} not found")
    return _out(*row)
