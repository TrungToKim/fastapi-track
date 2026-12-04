from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Venue(Base):
    __tablename__ = "venues"
    # TODO: the README lists the constraints: name is unique, capacity > 0 (a named CHECK).

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    city: Mapped[str] = mapped_column(String(100))
    capacity: Mapped[int]

    # TODO: the relationship `events` (back_populates="venue")
