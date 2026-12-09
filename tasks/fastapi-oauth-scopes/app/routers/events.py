"""Event routes. TODO 3: every route needs a token with the scopes in the README's table.

The routes that need to know the user already have `Security(get_current_user)`, without scopes.
The others have no check at all yet.
"""

from typing import Annotated

from fastapi import APIRouter, Response, Security

from app.deps import Principal, SessionDep, get_current_user
from app.schemas.api import BookingIn, BookingOut, EventIn, EventOut, SalesOut
from app.services import events as service

router = APIRouter(tags=["events"])


@router.get("/events", response_model=list[EventOut])
async def list_events(session: SessionDep):
    return await service.list_events(session)


@router.get("/events/{event_id}", response_model=EventOut)
async def get_event(event_id: int, session: SessionDep):
    return await service.get_event(session, event_id)


@router.post("/events", response_model=EventOut, status_code=201)
async def create_event(
    body: EventIn,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    return await service.create_event(session, principal.user, body)


@router.delete("/events/{event_id}", status_code=204)
async def delete_event(
    event_id: int,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
) -> Response:
    await service.delete_event(session, principal.user, event_id)
    return Response(status_code=204)


@router.get("/events/{event_id}/sales", response_model=SalesOut)
async def sales(
    event_id: int,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    return await service.sales(session, principal.user, event_id)


@router.post("/events/{event_id}/bookings", response_model=BookingOut, status_code=201)
async def book(
    event_id: int,
    body: BookingIn,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    return await service.book(session, principal.user, event_id, body)


@router.get("/me/bookings", response_model=list[BookingOut])
async def my_bookings(
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    return await service.my_bookings(session, principal.user)
