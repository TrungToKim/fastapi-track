"""Settings of the Tickets API. You don't need to change this file.

Values come from environment variables or a `.env` file in the repo folder. Tests build their own
`Settings(...)` and pass it to `create_app()`.
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DATABASE_URL = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"


class DatabaseSettings(BaseSettings):
    """Only the database URL: what migrations/env.py needs."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = DEFAULT_DATABASE_URL


class Settings(DatabaseSettings):
    db_echo: bool = False

    # 32+ random bytes: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
    jwt_secret: SecretStr
    jwt_issuer: str = "https://tickets.example"
    jwt_audience: str = "tickets-api"
    access_token_minutes: int = 15


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # jwt_secret comes from the environment
