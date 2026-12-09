"""Ticketly's settings: one typed class, read from the environment (or `.env`) once, at startup.

Every value is checked when the app starts. A missing or bad value stops the process with a clear
message (see `app/__main__.py`), instead of failing on the first request that needs it.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Only the database URL: what migrations/env.py needs."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str

    @field_validator("database_url")
    @classmethod
    def _async_postgres(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value


class Settings(DatabaseSettings):
    environment: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # How long /readyz waits for the database before it answers 503.
    ready_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    # 32+ random characters: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
    jwt_secret: SecretStr
    jwt_issuer: str = "https://ticketly.example"
    jwt_audience: str = "ticketly-api"
    access_token_minutes: int = Field(default=15, ge=1, le=60)

    @field_validator("jwt_secret")
    @classmethod
    def _long_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("must be at least 32 characters")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # the required values come from the environment
