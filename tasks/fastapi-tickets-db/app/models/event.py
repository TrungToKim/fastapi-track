from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    venue_id: Mapped[
        int
    ]  # TODO: a foreign key to venues.id; deleting a venue that has events must fail
    title: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # TODO: the relationships `venue` (back_populates="events") and `seats`
    # (back_populates="event"), seats ordered by Seat.id and deleted with their event.
