"""Event bodies. `EventOut` reads `event.venue` and `event.seats`: in async code they must already
be loaded when FastAPI builds the response, or reading them raises MissingGreenlet.
"""

from datetime import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field


class SeatIn(BaseModel):
    label: str = Field(min_length=1, max_length=10)
    price_cents: int = Field(ge=0)


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    venue_id: int
    starts_at: AwareDatetime
    seats: list[SeatIn] = Field(min_length=1, max_length=500)


class VenueBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    city: str


class SeatOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    label: str
    price_cents: int
    booked: bool


class SalesOut(BaseModel):
    event_id: int
    seats_sold: int
    revenue_cents: int


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organiser_id: int
    title: str
    starts_at: datetime
    venue: VenueBrief
    seats: list[SeatOut]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def seats_available(self) -> int:
        return sum(1 for seat in self.seats if not seat.booked)
