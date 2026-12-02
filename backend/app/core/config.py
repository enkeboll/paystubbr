from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = "development"
    app_name: str = "Paystubr"
    public_app_url: str = "http://localhost:8080"
    allowed_origins: str = "http://localhost:5173,http://localhost:3000,http://localhost:8080"

    registration_mode: Literal["INVITE_ONLY", "OPEN_SIGNUP"] = "INVITE_ONLY"
    bootstrap_invite_code: str = "paystubr-local-bootstrap"

    database_url: str = "postgresql+asyncpg://paystubr:paystubr_dev_password@localhost:5432/paystubr"
    procrastinate_database_url: str = "postgresql://paystubr:paystubr_dev_password@localhost:5432/paystubr"

    session_secret_key: str = Field(
        default="dev-only-replace-me-with-32-byte-secret-key-0000",
        min_length=16,
    )
    vault_master_key: str = Field(
        default="dev-only-32-byte-master-key-change-in-prod!!",
        min_length=16,
    )

    webauthn_rp_id: str = "localhost"
    webauthn_rp_name: str = "Paystubr"
    webauthn_origin: str = "http://localhost:5173"

    storage_backend: Literal["local", "s3"] = "local"
    local_vault_path: Path = Path("./.local_data/vault")
    backup_dir: Path = Path("./.local_data/backups")

    s3_bucket_name: str = "paystubr-vault"
    s3_endpoint_url: str = ""
    s3_region: str = "auto"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""

    ai_extractor_provider: Literal["disabled", "gemini", "openai", "ollama"] = "disabled"
    ai_extractor_model: str = "gemini-2.5-flash"
    ai_extractor_api_key: str = ""
    ollama_base_url: str = "http://localhost:11434"

    email_provider: Literal["console", "smtp"] = "console"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = "noreply@paystubr.local"

    bls_api_key: str = ""
    bea_api_key: str = ""

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_secure_cookie(self) -> bool:
        return self.public_app_url.startswith("https://") or self.environment == "production"

    @property
    def session_cookie_name(self) -> str:
        return "__Host-paystubr_session" if self.is_secure_cookie else "paystubr_session"


@lru_cache
def get_settings() -> Settings:
    return Settings()
