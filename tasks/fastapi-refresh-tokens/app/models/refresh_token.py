"""One row per refresh token ever issued. You don't need to change this file.

- `token_hash`: the SHA-256 of the token, as 64 hex characters. The token itself is never stored:
  someone who reads this table (a leaked backup, an SQL injection) gets nothing they can use.
- `family_id`: every token made by rotating another one keeps its family. One login = one family,
  so one device's tokens can be revoked together without touching the user's other devices.
- `used_at`: set when the token is exchanged for a new one. A token that already has `used_at` and
  comes back is a **reuse**: someone kept a copy.
- `revoked_at`: set for every token of a family on logout or when a reuse is detected.
"""

import uuid
from datetime import datetime

from sqlalchemy import CHAR, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)
    token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
