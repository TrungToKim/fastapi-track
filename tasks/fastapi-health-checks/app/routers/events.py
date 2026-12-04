"""The business API (a stand-in). You don't need to change this file."""

from fastapi import APIRouter

router = APIRouter(prefix="/v1")


@router.get("/events")
async def list_events() -> dict[str, list[dict[str, str]]]:
    return {"items": [{"title": "Rock Night"}]}
