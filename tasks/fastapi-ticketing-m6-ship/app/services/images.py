"""An event's image: owner-only replace and delete, and serving it to whoever may see the event.

The file is written first (under a generated name), then the event row is locked and pointed at
it, then the old file is deleted after the commit. Two uploads at the same moment both write their
own file; the lock orders the two updates, and each deletes the file it replaced, so exactly one
image is left on disk and in the row. A failure after the write deletes the new file.
"""

import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.core.uploads import stored_path, write_image
from app.models import Event, User, Venue
from app.services.events import get_visible_event, lock_own_event


def _remove(folder: Path, name: str | None) -> None:
    if name:
        stored_path(folder, name).unlink(missing_ok=True)


async def replace_image(
    session: AsyncSession, settings: Settings, owner: User, event_id: uuid.UUID, file: UploadFile
) -> tuple[str, int]:
    """Stores the upload as the event's image. Returns (content type, size)."""
    owned = await session.scalar(
        select(Event.id)
        .join(Event.venue)
        .where(Event.id == event_id, Venue.organiser_id == owner.id)
    )
    await session.commit()
    if owned is None:  # check before writing anything: a stranger's upload never touches the disk
        raise NotFoundError(f"Event {event_id} not found")
    name, content_type, size = await write_image(
        file, settings.upload_dir, settings.max_image_bytes
    )
    try:
        async with session.begin():
            event = await lock_own_event(session, owner, event_id)
            old = event.image_name
            event.image_name, event.image_type = name, content_type
    except BaseException:
        _remove(settings.upload_dir, name)
        raise
    _remove(settings.upload_dir, old)  # after the commit: the row never points at a missing file
    return content_type, size


async def image_file(
    session: AsyncSession, settings: Settings, event_id: uuid.UUID, user: User | None
) -> tuple[Path, str]:
    event = await get_visible_event(session, event_id, user)
    await session.commit()
    if event.image_name is None or event.image_type is None:
        raise NotFoundError(f"Event {event_id} has no image")
    return stored_path(settings.upload_dir, event.image_name), event.image_type


async def delete_image(
    session: AsyncSession, settings: Settings, owner: User, event_id: uuid.UUID
) -> None:
    async with session.begin():
        event = await lock_own_event(session, owner, event_id)
        old = event.image_name
        if old is None:
            raise NotFoundError(f"Event {event_id} has no image")
        event.image_name = event.image_type = None
    _remove(settings.upload_dir, old)
