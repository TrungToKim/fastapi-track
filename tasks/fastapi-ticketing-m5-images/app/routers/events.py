import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.deps import OptionalUser, Organiser, SessionDep
from app.schemas.base import Page
from app.schemas.events import EventIn, EventOut, EventPatch
from app.schemas.seats import SeatOut, SeatsCreated, SeatsIn
from app.services import events, seats

router = APIRouter(prefix="/events", tags=["events"])

Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[str | None, Query(max_length=500)]


@router.get("", response_model=Page[EventOut])
async def list_events(session: SessionDep, limit: Limit = 20, cursor: Cursor = None):
    items, next_cursor = await events.list_public_events(session, limit, cursor)
    return Page[EventOut](
        items=[EventOut.model_validate(e) for e in items], next_cursor=next_cursor
    )


@router.post("", response_model=EventOut, status_code=201)
async def create_event(body: EventIn, session: SessionDep, organiser: Organiser):
    return await events.create_event(session, organiser, body)


@router.get("/{event_id}", response_model=EventOut)
async def get_event(event_id: uuid.UUID, session: SessionDep, user: OptionalUser):
    return await events.get_visible_event(session, event_id, user)


@router.patch("/{event_id}", response_model=EventOut)
async def update_event(
    event_id: uuid.UUID, body: EventPatch, session: SessionDep, organiser: Organiser
):
    return await events.update_event(session, organiser, event_id, body)


@router.post("/{event_id}/publish", response_model=EventOut)
async def publish_event(event_id: uuid.UUID, session: SessionDep, organiser: Organiser):
    return await events.publish_event(session, organiser, event_id)


@router.post("/{event_id}/cancel", response_model=EventOut)
async def cancel_event(event_id: uuid.UUID, session: SessionDep, organiser: Organiser):
    return await events.cancel_event(session, organiser, event_id)


@router.post("/{event_id}/seats", response_model=SeatsCreated, status_code=201)
async def create_seats(
    event_id: uuid.UUID, body: SeatsIn, session: SessionDep, organiser: Organiser
):
    created = await seats.create_seats(session, organiser, event_id, body)
    return SeatsCreated(
        items=[
            SeatOut(
                id=s.id,
                section=s.section,
                row=s.row,
                number=s.number,
                price_cents=s.price_cents,
                status="available",
            )
            for s in created
        ]
    )


@router.get("/{event_id}/seats", response_model=Page[SeatOut])
async def list_seats(
    event_id: uuid.UUID,
    session: SessionDep,
    user: OptionalUser,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    cursor: Cursor = None,
):
    items, next_cursor = await seats.list_seats(session, event_id, user, limit, cursor)
    return Page[SeatOut](items=items, next_cursor=next_cursor)
