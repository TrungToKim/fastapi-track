"""Ticketly's tables (SQLAlchemy 2 models). The migrations in migrations/versions/ build the same
tables; the database, not the Python code, enforces every rule it can: keys, CHECKs, NOT NULLs.

The naming convention gives every constraint a stable name, so a downgrade can drop it again.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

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


class Venue(Base):
    __tablename__ = "venues"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
        CheckConstraint("length(btrim(city)) > 0", name="city_not_blank"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organiser_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = created_at()


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'published', 'cancelled')", name="status_known"),
        CheckConstraint("length(btrim(title)) > 0", name="title_not_blank"),
        # The public list filters on status and sorts by (starts_at, id): one index serves both.
        Index("ix_events_status_starts_at_id", "status", "starts_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    venue_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("venues.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'draft'"))
    created_at: Mapped[datetime] = created_at()

    venue: Mapped[Venue] = relationship(lazy="raise")


class Seat(Base):
    __tablename__ = "seats"
    __table_args__ = (
        UniqueConstraint("event_id", "section", "row", "number"),
        CheckConstraint("number > 0", name="number_positive"),
        CheckConstraint("price_cents >= 0", name="price_not_negative"),
        CheckConstraint("length(btrim(section)) > 0", name="section_not_blank"),
        CheckConstraint("length(btrim(row)) > 0", name="row_not_blank"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    section: Mapped[str] = mapped_column(String(50))
    row: Mapped[str] = mapped_column(String(10))
    number: Mapped[int]
    price_cents: Mapped[int]  # integer cents: never a float for money


# TODO (milestone 3): the auth tables, and a migration (0002) that creates them:
# - OAuthAccount ("oauth_accounts"): user_id (FK users, ON DELETE CASCADE), provider ("github"),
#   provider_user_id (the provider's id for the person, text). UNIQUE (provider, provider_user_id):
#   a GitHub account belongs to one user; UNIQUE (user_id, provider): one GitHub account per user.
# - RefreshToken ("refresh_tokens"): user_id, family_id, token_hash (SHA-256 hex, UNIQUE; never the
#   token), expires_at, used_at, revoked_at.
# - one row per "Sign in with GitHub" attempt between /start and the callback (the flow id's hash,
#   state, PKCE verifier, return_to, the user id of a link flow, expires_at). The name and
#   the columns are yours.
