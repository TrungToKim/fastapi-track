"""Ticketly's settings: one typed class, read from the environment (or `.env`) once, at startup.

Every value is checked when the app starts. A missing or bad value stops the process with a clear
message (see `app/__main__.py`), instead of failing on the first request that needs it.
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Only the database URL: what migrations/env.py needs."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # TODO: refuse a URL that doesn't start with postgresql+asyncpg:// (a field_validator).
    database_url: str


class Settings(DatabaseSettings):
    environment: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    # TODO: a port is 1 to 65535.
    port: int = 8000
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # How long /readyz waits for the database before it answers 503.
    # TODO: more than 0 and at most 30 seconds.
    ready_timeout_seconds: float = 2.0

    # 32+ random characters: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
    # TODO: refuse a secret shorter than 32 characters, without ever printing its value.
    jwt_secret: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # the required values come from the environment
