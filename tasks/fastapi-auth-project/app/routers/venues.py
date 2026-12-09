"""Venue routes. TODO 4: the scopes in the README's table."""

from fastapi import APIRouter

from app.deps import SessionDep
from app.schemas.venue import VenueCreate, VenueOut
from app.services import venues as service

router = APIRouter(prefix="/venues", tags=["venues"])


@router.get("", response_model=list[VenueOut])
async def list_venues(session: SessionDep):
    return await service.list_venues(session)


@router.post("", response_model=VenueOut, status_code=201)
async def create_venue(body: VenueCreate, session: SessionDep):
    return await service.create_venue(session, body)
