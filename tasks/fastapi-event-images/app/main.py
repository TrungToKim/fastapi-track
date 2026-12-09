from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.routers import images
from app.uploads import MULTIPART_OVERHEAD, MaxBodySizeMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    """Builds the app. Tests pass their own Settings (a temporary upload folder, a small limit)."""
    settings = settings or get_settings()
    app = FastAPI(title=settings.app_name)
    app.state.settings = settings
    app.state.events = {1: "Rock Night", 2: "Jazz Evening"}  # event id -> title
    app.state.images = {}  # event id -> set of stored file names

    # The limit for the whole request body: the biggest allowed file plus room for the multipart
    # headers around it.
    body_limit = settings.max_upload_bytes + MULTIPART_OVERHEAD
    app.add_middleware(MaxBodySizeMiddleware, max_bytes=body_limit)
    app.include_router(images.router)
    return app


app = create_app()
