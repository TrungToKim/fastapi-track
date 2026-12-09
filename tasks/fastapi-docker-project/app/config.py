"""Settings, read from environment variables at startup. You don't need to change this file.

In the container they come from Compose (`environment:`) or the platform, never from the image.
`DATABASE_URL` has no default: without it the app refuses to start.
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # After SIGTERM: readiness answers 503 for this long while the app keeps serving.
    drain_seconds: float = Field(default=2.0, ge=0)
    # The whole readiness check must finish within this.
    readiness_timeout: float = Field(default=1.0, gt=0, le=10)
