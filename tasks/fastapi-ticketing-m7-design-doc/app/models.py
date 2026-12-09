"""Ticketly's tables (SQLAlchemy 2 models). The migrations in migrations/versions/ build the same
tables; the database, not the Python code, enforces every rule it can: keys, CHECKs, NOT NULLs.

The naming convention gives every constraint a stable name, so a downgrade can drop it again.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CHAR,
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
        CheckConstraint(
            "image_type IS NULL OR image_type IN ('image/png', 'image/jpeg', 'image/webp')",
            name="image_type_known",
        ),
        CheckConstraint("(image_name IS NULL) = (image_type IS NULL)", name="image_complete"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    venue_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("venues.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'draft'"))
    # The stored image: a name this app generated (never the client's) and its checked type.
    image_name: Mapped[str | None] = mapped_column(String(64))
    image_type: Mapped[str | None] = mapped_column(String(20))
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


class OAuthAccount(Base):
    """A provider account linked to a user, found by the provider's user id, never by email."""

    __tablename__ = "oauth_accounts"
    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id"),  # one user per provider account
        UniqueConstraint("user_id", "provider"),  # one account per provider for each user
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(50))
    provider_user_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()


class RefreshToken(Base):
    """One row per refresh token. Only its SHA-256 is stored; a login starts a family."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)
    token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)
    created_at: Mapped[datetime] = created_at()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OAuthFlow(Base):
    """One "Sign in with GitHub" attempt, between /start and the callback. The browser holds a
    random flow id in a cookie; the row is found by the id's SHA-256 and deleted when used."""

    __tablename__ = "oauth_flows"

    id_hash: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    state: Mapped[str] = mapped_column(String(128))
    code_verifier: Mapped[str] = mapped_column(String(128))
    return_to: Mapped[str] = mapped_column(String(2048))
    # Set for a link flow: the signed-in user the provider account will be linked to.
    link_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Hold(Base):
    """A buyer's claim on some seats until `expires_at`. An expired hold is simply ignored, and
    its seats are freed by the next write that wants them (lazy expiry: no background job).

    `status`: active, released (by its buyer) or used (checked out). A released or used hold
    keeps its row, so a late checkout can be told why (409 hold-released, hold-used), but loses
    its hold_seats rows: only an active hold has seats."""

    __tablename__ = "holds"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'released', 'used')", name="status_known"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    buyer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()


class HoldSeat(Base):
    """The seats of a hold. UNIQUE (seat_id): a seat is in at most one hold row at a time, so two
    holds can never both have it, even if the application code had a race."""

    __tablename__ = "hold_seats"

    hold_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("holds.id", ondelete="CASCADE"), primary_key=True
    )
    seat_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("seats.id", ondelete="CASCADE"), primary_key=True, unique=True
    )


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        # One order per (buyer, Idempotency-Key): a retry finds the first order instead of buying
        # twice. Per buyer: another buyer's key is a different key.
        UniqueConstraint("buyer_id", "idempotency_key"),
        CheckConstraint("status IN ('paid')", name="status_known"),
        CheckConstraint("total_cents >= 0", name="total_not_negative"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    buyer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="RESTRICT"), index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(CHAR(64))  # SHA-256 of the request body
    status: Mapped[str] = mapped_column(String(20))
    total_cents: Mapped[int]
    created_at: Mapped[datetime] = created_at()


class OrderItem(Base):
    """A ticket: one sold seat. UNIQUE (seat_id): a seat is sold once, ever."""

    __tablename__ = "order_items"
    __table_args__ = (CheckConstraint("price_cents >= 0", name="price_not_negative"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), index=True
    )
    seat_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("seats.id", ondelete="RESTRICT"), unique=True
    )
    price_cents: Mapped[int]  # the seat's price when it was sold
