import uuid

from pydantic import Field

from app.schemas.base import CamelModel


class VenueIn(CamelModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    city: str = Field(min_length=1, max_length=100, pattern=r"\S")


class VenueOut(CamelModel):
    id: uuid.UUID
    organiser_id: uuid.UUID
    name: str
    city: str


class VenueSummary(CamelModel):
    id: uuid.UUID
    name: str
    city: str
