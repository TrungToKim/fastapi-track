from pydantic import BaseModel, Field


class BookingCreate(BaseModel):
    labels: list[str] = Field(min_length=1, max_length=20)
    customer: str = Field(min_length=1, max_length=200)


class BookingOut(BaseModel):
    event_id: int
    customer: str
    labels: list[str]
