from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.core.config import Settings


def get_app_settings(request: Request) -> Settings:
    """The settings this app was built with (create_app stores them on app.state)."""
    return request.app.state.settings


def get_event_title(event_id: int, request: Request) -> str:
    """The event's title, or 404 when the event does not exist."""
    events: dict[int, str] = request.app.state.events
    if event_id not in events:
        raise HTTPException(status_code=404, detail="Event not found")
    return events[event_id]


def get_image_index(request: Request) -> dict[int, set[str]]:
    """Which stored file names belong to which event."""
    return request.app.state.images


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
EventTitleDep = Annotated[str, Depends(get_event_title)]
ImageIndexDep = Annotated[dict[int, set[str]], Depends(get_image_index)]
