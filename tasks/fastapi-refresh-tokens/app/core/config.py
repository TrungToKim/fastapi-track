"""Settings of the Tickets API. You don't need to change this file.

Values come from environment variables or a `.env` file in the repo folder (`JWT_SECRET=...`). The
tests pass their own `Settings(...)`.
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
    db_echo: bool = False

    # 32 or more random bytes, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
    # No default: an app that forgot to set it must not start with a guessable key.
    jwt_secret: SecretStr
    jwt_issuer: str = "https://tickets.example"
    jwt_audience: str = "tickets-api"
    access_token_minutes: int = 15
    refresh_token_days: int = 14


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # jwt_secret comes from the environment
