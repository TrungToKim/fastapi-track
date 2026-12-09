"""Settings of the Tickets API. You don't need to change this file.

`DATABASE_URL` (an environment variable or a line in `.env`) wins over the default, which is the
track's Compose PostgreSQL on port 5434.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
    db_echo: bool = False  # True prints every SQL statement: handy for spotting N+1 queries


@lru_cache
def get_settings() -> Settings:
    return Settings()
