import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from app.schemas.base import CamelModel
from app.schemas.venues import VenueSummary


class EventIn(CamelModel):
    venue_id: uuid.UUID
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")
    starts_at: AwareDatetime  # a time without a zone is ambiguous: 400


class EventPatch(CamelModel):
    """Only the fields that are sent change. `null` is not a value for either of them, and any
    other field (`venueId`: an event doesn't move) is a 400, not silently ignored."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"\S")
    starts_at: AwareDatetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_nulls(cls, data: Any) -> Any:
        if isinstance(data, dict):
            nulls = sorted(k for k, v in data.items() if v is None)
            if nulls:
                raise ValueError(f"{', '.join(nulls)} can't be null")
        return data


class EventOut(CamelModel):
    id: uuid.UUID
    title: str
    starts_at: datetime
    status: Literal["draft", "published", "cancelled"]
    venue: VenueSummary


class ImageOut(CamelModel):
    event_id: uuid.UUID
    content_type: str
    size: int
