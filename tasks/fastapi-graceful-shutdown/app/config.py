"""Settings, read from environment variables (or `.env`). You don't need to change this file.

In a container they come from the platform at start (`docker run -e`, Compose `environment:`), never
from the image.
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
    host: str = "0.0.0.0"
    port: int = 8000
    # After SIGTERM: how long readiness answers 503 while the app still serves, so the load
    # balancer stops sending new requests before the server stops accepting them.
    drain_seconds: float = Field(default=2.0, ge=0)
    # Then: how long Uvicorn waits for in-flight requests before it cancels them.
    shutdown_timeout: int = Field(default=5, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
