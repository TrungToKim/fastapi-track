from typing import Annotated

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from fastapi.responses import FileResponse

from app.deps import EventTitleDep, ImageIndexDep, SettingsDep

router = APIRouter(prefix="/events/{event_id}/images", tags=["images"])

# Only names this app made itself: 32 hex characters and a known extension.
STORED_NAME = r"^[0-9a-f]{32}\.(png|jpg)$"
MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg"}


# TODO: POST /events/{event_id}/images (status 201)
#   - takes `file: UploadFile`, the event (EventTitleDep: 404 for unknown events), the settings and
#     the image index
#   - saves it with save_upload(file, settings.upload_dir, settings.max_upload_bytes)
#   - remembers the stored name in the image index for this event
#   - answers {"event_id": ..., "filename": <stored name>, "content_type": ..., "size": ...}


@router.get("/{filename}")
async def get_image(
    event_id: int,
    filename: Annotated[str, PathParam(pattern=STORED_NAME)],
    _event: EventTitleDep,
    settings: SettingsDep,
    index: ImageIndexDep,
) -> FileResponse:
    if filename not in index.get(event_id, set()):
        raise HTTPException(status_code=404, detail="Image not found")
    path = settings.upload_dir / filename
    return FileResponse(path, media_type=MEDIA_TYPES[path.suffix])
