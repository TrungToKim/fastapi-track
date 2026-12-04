"""users, venues, events and seats

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_PK = {"primary_key": True, "server_default": sa.text("gen_random_uuid()")}


def created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), **UUID_PK),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=True),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("email_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        created_at(),
        sa.CheckConstraint("role IN ('buyer', 'organiser')", name=op.f("ck_users_role_known")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)

    op.create_table(
        "venues",
        sa.Column("id", sa.Uuid(), **UUID_PK),
        sa.Column("organiser_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("city", sa.String(100), nullable=False),
        created_at(),
        sa.CheckConstraint("length(btrim(name)) > 0", name=op.f("ck_venues_name_not_blank")),
        sa.CheckConstraint("length(btrim(city)) > 0", name=op.f("ck_venues_city_not_blank")),
        sa.ForeignKeyConstraint(
            ["organiser_id"],
            ["users.id"],
            name=op.f("fk_venues_organiser_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_venues")),
    )
    op.create_index(op.f("ix_venues_organiser_id"), "venues", ["organiser_id"])

    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(), **UUID_PK),
        sa.Column("venue_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), server_default=sa.text("'draft'"), nullable=False),
        created_at(),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'cancelled')", name=op.f("ck_events_status_known")
        ),
        sa.CheckConstraint("length(btrim(title)) > 0", name=op.f("ck_events_title_not_blank")),
        sa.ForeignKeyConstraint(
            ["venue_id"], ["venues.id"], name=op.f("fk_events_venue_id_venues"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_events")),
    )
    op.create_index(op.f("ix_events_venue_id"), "events", ["venue_id"])
    op.create_index("ix_events_status_starts_at_id", "events", ["status", "starts_at", "id"])

    op.create_table(
        "seats",
        sa.Column("id", sa.Uuid(), **UUID_PK),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("section", sa.String(50), nullable=False),
        sa.Column("row", sa.String(10), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("price_cents", sa.Integer(), nullable=False),
        sa.CheckConstraint("number > 0", name=op.f("ck_seats_number_positive")),
        sa.CheckConstraint("price_cents >= 0", name=op.f("ck_seats_price_not_negative")),
        sa.CheckConstraint("length(btrim(section)) > 0", name=op.f("ck_seats_section_not_blank")),
        sa.CheckConstraint("length(btrim(row)) > 0", name=op.f("ck_seats_row_not_blank")),
        sa.ForeignKeyConstraint(
            ["event_id"], ["events.id"], name=op.f("fk_seats_event_id_events"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_seats")),
        sa.UniqueConstraint(
            "event_id",
            "section",
            "row",
            "number",
            name=op.f("uq_seats_event_id_section_row_number"),
        ),
    )


def downgrade() -> None:
    op.drop_table("seats")
    op.drop_table("events")
    op.drop_table("venues")
    op.drop_table("users")
