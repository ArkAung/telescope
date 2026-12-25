"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Web feed source
    source_feed_url: str = ""
    source_label: str = "Document Feed"
    scan_interval_hours: int = 48
    initial_scrape_pages: int = 2

    # Storage
    data_dir: str = "./data"

    # OCR configuration
    ocr_provider: Literal["rapidocr", "gemini"] = "rapidocr"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"

    # Email configuration
    email_provider: Literal["console", "resend", "smtp"] = "console"
    email_from: str = "Telescope Alerts <alerts@example.com>"
    resend_api_key: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_pass: str | None = None

    # Web app / security
    base_url: str = "http://localhost:8000"
    admin_api_key: str | None = None
    enable_scheduler: bool = True

    @property
    def db_path(self) -> Path:
        data_path = Path(self.data_dir)
        data_path.mkdir(parents=True, exist_ok=True)
        return data_path / "telescope.db"

    @property
    def effective_ocr_provider(self) -> str:
        if self.ocr_provider == "gemini" and self.gemini_api_key:
            return "gemini"
        return "rapidocr"


@lru_cache
def get_settings() -> Settings:
    return Settings()
