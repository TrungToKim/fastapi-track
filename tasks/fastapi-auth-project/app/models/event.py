from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.seat import Seat
    from app.models.venue import Venue


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    venue_id: Mapped[int] = mapped_column(ForeignKey("venues.id", ondelete="RESTRICT"), index=True)
    organiser_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    venue: Mapped["Venue"] = relationship(back_populates="events", lazy="raise")
    seats: Mapped[list["Seat"]] = relationship(
        back_populates="event",
        order_by="Seat.id",
        cascade="all, delete-orphan",
        passive_deletes=True,  # the database's ON DELETE CASCADE deletes the seats
        lazy="raise",
    )
