"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

import os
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

    # Branding / localization
    app_name: str = "Telescope"
    app_locale: Literal["en", "my"] = "en"
    hero_subtitle_en: str = ""
    hero_subtitle_my: str = ""
    id_label_en: str = ""
    id_label_my: str = ""

    # Web feed source
    source_feed_url: str = ""
    source_label: str = "Document Feed"
    scan_interval_hours: int = 48
    initial_scrape_pages: int = 2
    exclude_caption_patterns: str = ""

    # Storage
    storage_backend: Literal["auto", "sqlite", "firestore"] = "auto"
    data_dir: str = "./data"
    firestore_project_id: str | None = None
    firestore_database_id: str = "telescope-db"

    # OCR configuration
    ocr_provider: Literal["rapidocr", "gemini", "hybrid"] = "rapidocr"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.1-flash-lite"

    # Bot DM notification adapter (generic webhook/REST interface)
    bot_api_base_url: str = ""
    bot_token: str | None = None
    bot_handle: str = ""
    bot_deep_link_base: str = ""
    bot_webhook_secret: str | None = None
    bot_webhook_header: str = "X-Bot-Webhook-Secret"
    admin_chat_id: str | None = None

    # Email configuration (optional fallback alongside Bot DM)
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
    admin_api_key_sha256: str | None = None
    bot_webhook_secret_sha256: str | None = None
    enable_api_docs: bool = False
    rate_limit_enabled: bool = True
    enable_scheduler: bool = True

    @property
    def has_admin_auth(self) -> bool:
        return bool((self.admin_api_key or "").strip() or (self.admin_api_key_sha256 or "").strip())

    @property
    def has_webhook_auth(self) -> bool:
        return bool((self.bot_webhook_secret or "").strip() or (self.bot_webhook_secret_sha256 or "").strip())

    @property
    def db_path(self) -> Path:
        data_path = Path(self.data_dir)
        data_path.mkdir(parents=True, exist_ok=True)
        return data_path / "telescope.db"

    @property
    def effective_storage_backend(self) -> str:
        if self.storage_backend == "firestore":
            return "firestore"
        if self.storage_backend == "sqlite":
            return "sqlite"
        return "firestore" if os.environ.get("K_SERVICE") else "sqlite"

    @property
    def effective_ocr_provider(self) -> str:
        if self.ocr_provider in ("gemini", "hybrid") and self.gemini_api_key:
            return self.ocr_provider
        return "rapidocr"


@lru_cache
def get_settings() -> Settings:
    return Settings()
