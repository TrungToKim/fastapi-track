import uuid

from fastapi import APIRouter

from app.deps import Organiser, SessionDep
from app.schemas.venues import VenueIn, VenueOut
from app.services import venues

router = APIRouter(prefix="/venues", tags=["venues"])


@router.post("", response_model=VenueOut, status_code=201)
async def create_venue(body: VenueIn, session: SessionDep, organiser: Organiser):
    return await venues.create_venue(session, organiser, body)


@router.get("/{venue_id}", response_model=VenueOut)
async def get_venue(venue_id: uuid.UUID, session: SessionDep):
    return await venues.get_venue(session, venue_id)
