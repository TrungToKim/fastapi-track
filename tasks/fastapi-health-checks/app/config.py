"""Settings, read from environment variables (or `.env`). You don't need to change this file."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
    # Required, no default: a missing key stops the app at startup instead of letting it run open.
    api_key: SecretStr = Field(min_length=16)
    # The whole readiness check (getting a connection and SELECT 1) must finish within this.
    readiness_timeout: float = Field(default=1.0, gt=0, le=10)
