"""
Centralized application configuration.

Uses pydantic-settings to load environment variables from the OS or a .env file.
All other modules MUST import settings from here. Never read os.environ directly.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Strongly-typed application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application ----------------------------------------------------------
    app_name: str = Field(default="datascraper-pro")
    app_env: Literal["development", "staging", "production"] = Field(default="development")
    log_level: str = Field(default="INFO")

    # --- API ------------------------------------------------------------------
    api_host: str = Field(default="0.0.0.0")
    api_port: int = Field(default=8000)

    # --- Database -------------------------------------------------------------
    postgres_user: str = Field(default="datascraper")
    postgres_password: str = Field(default="datascraper_secret")
    postgres_db: str = Field(default="datascraper")
    postgres_host: str = Field(default="db")
    postgres_port: int = Field(default=5432)

    # --- Scraper --------------------------------------------------------------
    scraper_base_url: str = Field(default="https://www.in.gov.br")
    scraper_target_path: str = Field(default="/leiturajornal")
    scraper_default_section: str = Field(default="do1")
    scraper_user_agent: str = Field(
        default=(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    )
    scraper_timeout_seconds: int = Field(default=30, ge=1)
    scraper_max_retries: int = Field(default=3, ge=1)
    scraper_backoff_seconds: float = Field(default=2.0, ge=0)

    # --- Worker ---------------------------------------------------------------
    worker_interval_seconds: int = Field(default=300, ge=1)
    worker_concurrency: int = Field(default=2, ge=1)

    # --- Computed -------------------------------------------------------------
    @computed_field  # type: ignore[misc]
    @property
    def database_url_async(self) -> str:
        """SQLAlchemy async URL (asyncpg driver)."""
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @computed_field  # type: ignore[misc]
    @property
    def database_url_sync(self) -> str:
        """SQLAlchemy sync URL (psycopg2 driver) - useful for migrations."""
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings accessor."""
    return Settings()


settings = get_settings()
