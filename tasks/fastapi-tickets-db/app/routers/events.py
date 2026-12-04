from fastapi import APIRouter

from app.deps import SessionDep
from app.schemas.event import EventCreate, EventOut
from app.services import events as service

router = APIRouter(prefix="/events", tags=["events"])


@router.get("", response_model=list[EventOut])
async def list_events(session: SessionDep):
    return await service.list_events(session)


@router.post("", response_model=EventOut, status_code=201)
async def create_event(body: EventCreate, session: SessionDep):
    return await service.create_event(session, body)


@router.get("/{event_id}", response_model=EventOut)
async def get_event(event_id: int, session: SessionDep):
    return await service.get_event(session, event_id)
