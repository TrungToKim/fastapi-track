from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Seat(Base):
    __tablename__ = "seats"
    __table_args__ = (
        UniqueConstraint("event_id", "label"),
        CheckConstraint("price_cents >= 0", name="price_not_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    # TODO 3: replace `label` ("A12") with `row_label` ("A") and `seat_number` (12). See the README.
    label: Mapped[str] = mapped_column(String(10))
    price_cents: Mapped[int]
    booked_by: Mapped[str | None] = mapped_column(String(200))
