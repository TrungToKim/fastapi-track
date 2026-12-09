from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.event import Event


class Venue(Base):
    __tablename__ = "venues"
    __table_args__ = (CheckConstraint("capacity > 0", name="capacity_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    city: Mapped[str] = mapped_column(String(100))
    capacity: Mapped[int]

    # lazy="raise": reading a relationship that wasn't loaded fails at once, with a clear error,
    # instead of trying lazy IO (MissingGreenlet in async code).
    events: Mapped[list["Event"]] = relationship(back_populates="venue", lazy="raise")
