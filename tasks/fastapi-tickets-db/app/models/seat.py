from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Seat(Base):
    __tablename__ = "seats"
    # TODO: one label per event (UNIQUE (event_id, label)) and price_cents >= 0 (a named CHECK).

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int]  # TODO: a foreign key to events.id; deleting an event deletes its seats
    label: Mapped[str] = mapped_column(String(10))
    price_cents: Mapped[int]
    booked_by: Mapped[str | None] = mapped_column(String(200))

    # TODO: the relationship `event` (back_populates="seats")

    @property
    def booked(self) -> bool:
        return self.booked_by is not None
