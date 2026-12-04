"""Event routes. TODO 4: the scopes in the README's table."""

from typing import Annotated

from fastapi import APIRouter, Security

from app.deps import Principal, SessionDep, get_current_user
from app.schemas.event import EventCreate, EventOut, SalesOut
from app.services import events as service

router = APIRouter(prefix="/events", tags=["events"])


@router.get("", response_model=list[EventOut])
async def list_events(session: SessionDep):
    return await service.list_events(session)


@router.post("", response_model=EventOut, status_code=201)
async def create_event(
    body: EventCreate,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    return await service.create_event(session, body, principal.user.id)


@router.get("/{event_id}", response_model=EventOut)
async def get_event(event_id: int, session: SessionDep):
    return await service.get_event(session, event_id)


@router.get("/{event_id}/sales", response_model=SalesOut)
async def sales(
    event_id: int,
    session: SessionDep,
    principal: Annotated[Principal, Security(get_current_user)],
):
    return await service.sales(session, event_id, principal.user.id)
