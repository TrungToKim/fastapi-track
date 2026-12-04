from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings. Each field can come from an environment variable, e.g. TICKETS_UPLOAD_DIR."""

    model_config = SettingsConfigDict(env_prefix="TICKETS_", env_file=".env", extra="ignore")

    app_name: str = "Tickets API"
    upload_dir: Path = Path("uploads")
    max_upload_bytes: int = Field(default=2_000_000, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
