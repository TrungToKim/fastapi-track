from pydantic import BaseModel, Field


class BookingCreate(BaseModel):
    labels: list[str] = Field(min_length=1, max_length=20)


class BookingOut(BaseModel):
    event_id: int
    labels: list[str]


class MyBooking(BaseModel):
    event_id: int
    label: str
