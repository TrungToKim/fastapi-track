"""An event's image: owner-only replace and delete, and serving it to whoever may see the event."""

import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import User


async def replace_image(
    session: AsyncSession, settings: Settings, owner: User, event_id: uuid.UUID, file: UploadFile
) -> tuple[str, int]:
    """TODO: store the upload as the event's image; return (content type, size).

    - not the owner's event: NotFoundError, and nothing written to disk (check before writing);
    - write the file (write_image), then lock the event row, point it at the new file and commit,
      then delete the file it replaced. If anything fails after the write, delete the new file.
    - Six uploads at the same moment must leave exactly one file on disk: the lock orders the
      updates, and each upload deletes the file it replaced.
    """
    raise NotImplementedError


async def image_file(
    session: AsyncSession, settings: Settings, event_id: uuid.UUID, user: User | None
) -> tuple[Path, str]:
    """TODO: (path, stored content type) of the image of an event the caller may see (a draft
    only for its organiser); NotFoundError when there is none."""
    raise NotImplementedError


async def delete_image(
    session: AsyncSession, settings: Settings, owner: User, event_id: uuid.UUID
) -> None:
    """TODO: the owner removes the image: clear the columns, commit, delete the file.
    No image (or not theirs): NotFoundError."""
    raise NotImplementedError
