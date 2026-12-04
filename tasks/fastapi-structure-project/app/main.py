"""The Tickets API in one file. It works, but it is time to give it a real structure.

Read the task README first: it lists the layout to build and the problems to fix on the way
(config, error bodies and the image upload).
"""

import os
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", "uploads"))
APP_NAME = os.environ.get("APP_NAME", "Tickets API")

app = FastAPI(title=APP_NAME)

# Module-level dicts: every app (and every test) shares the same data.
VENUES: dict[int, dict] = {}
EVENTS: dict[int, dict] = {}
IMAGES: dict[int, list[str]] = {}


class VenueIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    city: str = Field(min_length=1, max_length=100)
    capacity: int = Field(gt=0)


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    venue_id: int
    starts_at: datetime
    tickets: int = Field(gt=0)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/info")
def info():
    return {
        "app_name": APP_NAME,
        "environment": os.environ.get("ENVIRONMENT", "dev"),
        "debug": os.environ.get("DEBUG") == "1",
    }


@app.get("/venues")
def list_venues():
    return list(VENUES.values())


@app.post("/venues", status_code=201)
def create_venue(venue: VenueIn):
    venue_id = len(VENUES) + 1
    VENUES[venue_id] = {"id": venue_id, **venue.model_dump()}
    return VENUES[venue_id]


@app.get("/venues/{venue_id}")
def get_venue(venue_id: int):
    if venue_id not in VENUES:
        raise HTTPException(status_code=404, detail="Venue not found")
    return VENUES[venue_id]


@app.get("/events")
def list_events():
    return list(EVENTS.values())


@app.post("/events", status_code=201)
def create_event(event: EventIn):
    venue = VENUES.get(event.venue_id)
    if venue is None:
        return JSONResponse({"message": "no such venue"}, status_code=404)
    if event.tickets > venue["capacity"]:
        return JSONResponse({"error": "too many tickets"}, status_code=409)
    event_id = len(EVENTS) + 1
    EVENTS[event_id] = {"id": event_id, **event.model_dump()}
    return EVENTS[event_id]


@app.get("/events/{event_id}")
def get_event(event_id: int):
    if event_id not in EVENTS:
        raise HTTPException(status_code=404, detail="Event not found")
    return EVENTS[event_id]


@app.post("/events/{event_id}/images", status_code=201)
async def upload_image(event_id: int, file: UploadFile):
    if event_id not in EVENTS:
        raise HTTPException(status_code=404, detail="Event not found")
    # Unsafe: trusts the header, reads everything into memory, and uses the client's file name.
    if file.content_type not in ("image/png", "image/jpeg"):
        raise HTTPException(status_code=415, detail="Only PNG and JPEG")
    data = await file.read()
    if len(data) > 2_000_000:
        raise HTTPException(status_code=413, detail="Too big")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (UPLOAD_DIR / file.filename).write_bytes(data)
    IMAGES.setdefault(event_id, []).append(file.filename)
    return {
        "event_id": event_id,
        "filename": file.filename,
        "content_type": file.content_type,
        "size": len(data),
    }


@app.get("/events/{event_id}/images/{filename}")
def get_image(event_id: int, filename: str):
    if filename not in IMAGES.get(event_id, []):
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(UPLOAD_DIR / filename)
