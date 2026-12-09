import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.schemas.base import CamelModel

MAX_SEATS_PER_HOLD = 10


# Ids are opaque strings to clients: one that isn't a seat of the event is a 422 from the
# service (seat-not-in-event), not a 400 here.
OpaqueId = Annotated[str, Field(min_length=1, max_length=100)]


class HoldIn(CamelModel):
    seat_ids: list[OpaqueId] = Field(min_length=1, max_length=MAX_SEATS_PER_HOLD)

    @field_validator("seat_ids")
    @classmethod
    def _unique(cls, seat_ids: list[str]) -> list[str]:
        if len(set(seat_ids)) != len(seat_ids):
            raise ValueError("each seat once")
        return seat_ids


class HoldOut(CamelModel):
    id: uuid.UUID
    event_id: uuid.UUID
    seat_ids: list[uuid.UUID]
    expires_at: datetime


class CheckoutIn(CamelModel):
    """Only the hold: the server works out what it costs."""

    hold_id: OpaqueId


class TicketOut(CamelModel):
    id: uuid.UUID
    seat_id: uuid.UUID
    section: str
    row: str
    number: int
    price_cents: int


class OrderOut(CamelModel):
    id: uuid.UUID
    event_id: uuid.UUID
    status: Literal["paid"]
    total_cents: int
    tickets: list[TicketOut]
    created_at: datetime
