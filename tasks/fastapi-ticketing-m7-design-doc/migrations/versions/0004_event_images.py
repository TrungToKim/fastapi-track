"""events.image_name and events.image_type

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("events", sa.Column("image_name", sa.String(64), nullable=True))
    op.add_column("events", sa.Column("image_type", sa.String(20), nullable=True))
    op.create_check_constraint(
        "image_type_known",
        "events",
        "image_type IS NULL OR image_type IN ('image/png', 'image/jpeg', 'image/webp')",
    )
    op.create_check_constraint(
        "image_complete", "events", "(image_name IS NULL) = (image_type IS NULL)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_events_image_complete"), "events", type_="check")
    op.drop_constraint(op.f("ck_events_image_type_known"), "events", type_="check")
    op.drop_column("events", "image_type")
    op.drop_column("events", "image_name")
