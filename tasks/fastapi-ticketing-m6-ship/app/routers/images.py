"""PUT, GET and DELETE /events/{event_id}/image."""

import uuid

from fastapi import APIRouter, Response, UploadFile
from fastapi.responses import FileResponse

from app.deps import OptionalUser, Organiser, SessionDep, SettingsDep
from app.schemas.events import ImageOut
from app.services import images

router = APIRouter(prefix="/events/{event_id}/image", tags=["images"])


@router.put("", response_model=ImageOut)
async def put_image(
    event_id: uuid.UUID,
    file: UploadFile,
    session: SessionDep,
    settings: SettingsDep,
    organiser: Organiser,
):
    content_type, size = await images.replace_image(session, settings, organiser, event_id, file)
    return ImageOut(event_id=event_id, content_type=content_type, size=size)


@router.get("")
async def get_image(
    event_id: uuid.UUID, session: SessionDep, settings: SettingsDep, user: OptionalUser
) -> FileResponse:
    path, content_type = await images.image_file(session, settings, event_id, user)
    # The type we checked when it was stored, and nosniff: a browser never guesses another type.
    return FileResponse(
        path, media_type=content_type, headers={"X-Content-Type-Options": "nosniff"}
    )


@router.delete("", status_code=204)
async def delete_image(
    event_id: uuid.UUID, session: SessionDep, settings: SettingsDep, organiser: Organiser
) -> Response:
    await images.delete_image(session, settings, organiser, event_id)
    return Response(status_code=204)
