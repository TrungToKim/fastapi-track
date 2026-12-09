"""Ticketly's tables (SQLAlchemy 2 models). The migrations in migrations/versions/ build the same
tables; the database, not the Python code, enforces every rule it can: keys, CHECKs, NOT NULLs.

The naming convention gives every constraint a stable name, so a downgrade can drop it again.

`User` is written (the access-token dependency in deps.py loads it).
TODO: the models `Venue`, `Event` and `Seat` (the README lists their columns and rules), then a
migration that creates all four tables (migrations/versions/0001_...py). `Event.venue` must be a
relationship: the routes return each event with its venue.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    MetaData,
    String,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def uuid_pk() -> Mapped[uuid.UUID]:
    # The database makes the id, so rows inserted with plain SQL get one too.
    return mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))


def created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('buyer', 'organiser')", name="role_known"),
        # One account per email, whatever its case: "Ana@x.com" and "ana@x.com" are one address.
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str | None] = mapped_column(String(255))  # NULL: provider login only
    role: Mapped[str] = mapped_column(String(20))
    email_verified: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = created_at()
