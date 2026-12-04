"""The business API (kept small). You don't need to change this file."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Event

router = APIRouter(prefix="/events", tags=["events"])
Session = Annotated[AsyncSession, Depends(get_session)]


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class EventOut(BaseModel):
    id: int
    title: str


@router.get("")
async def list_events(session: Session) -> dict[str, list[EventOut]]:
    rows = (await session.scalars(select(Event).order_by(Event.id))).all()
    return {"items": [EventOut(id=e.id, title=e.title) for e in rows]}


@router.post("", status_code=201)
async def create_event(body: EventIn, session: Session) -> EventOut:
    event = Event(title=body.title)
    session.add(event)
    await session.commit()
    return EventOut(id=event.id, title=event.title)
