import uuid
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import CamelModel

MAX_SEATS_PER_REQUEST = 2000


class SectionIn(CamelModel):
    """One price zone: every row gets seats numbered 1..seatsPerRow."""

    name: str = Field(min_length=1, max_length=50, pattern=r"\S")
    rows: list[str] = Field(min_length=1, max_length=100)
    seats_per_row: int = Field(ge=1, le=200)
    price_cents: int = Field(ge=0, le=100_000_000, strict=True)  # integer cents, never a float

    @field_validator("rows")
    @classmethod
    def _rows(cls, rows: list[str]) -> list[str]:
        if any(not r.strip() or len(r) > 10 for r in rows):
            raise ValueError("each row is 1 to 10 characters")
        if len(set(rows)) != len(rows):
            raise ValueError("rows must be unique")
        return rows


class SeatsIn(CamelModel):
    sections: list[SectionIn] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _not_too_many(self) -> "SeatsIn":
        total = sum(len(s.rows) * s.seats_per_row for s in self.sections)
        if total > MAX_SEATS_PER_REQUEST:
            raise ValueError(f"at most {MAX_SEATS_PER_REQUEST} seats per request, got {total}")
        return self


SeatStatus = Literal["available", "held", "sold"]


class SeatOut(CamelModel):
    id: uuid.UUID
    section: str
    row: str
    number: int
    price_cents: int
    status: SeatStatus


class SeatsCreated(CamelModel):
    items: list[SeatOut]
