"""Strict environment-driven configuration (pydantic-settings).

Secrets are never hard-coded: the dev default JWT secret is refused when ENVIRONMENT=production.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[5]
_DEV_SECRET = "dev-only-insecure-secret-change-me-please-0123456789"  # noqa: S105 - refused in production


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False)

    environment: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "MedCostIQ API"
    api_prefix: str = "/api/v1"

    database_url: str = "sqlite+aiosqlite:///./var/medcostiq.db"
    redis_url: str = "redis://localhost:6379/0"
    redis_required: bool = False

    jwt_secret: SecretStr = SecretStr(_DEV_SECRET)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "medcostiq"
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=7, ge=1, le=60)
    refresh_cookie_name: str = "mciq_refresh"
    # A just-rotated refresh token replayed within this window while its family still has a live token is a
    # benign concurrent refresh (two tabs / parallel requests), not theft (Auth0-style "reuse interval").
    refresh_reuse_grace_seconds: int = Field(default=15, ge=0, le=120)
    cookie_secure: bool = False

    # NoDecode: accept a plain comma-separated env value (CORS_ORIGINS=http://a,http://b) as well as JSON
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    trust_proxy_headers: bool = False

    artifacts_dir: Path = REPO_ROOT / "ml" / "artifacts"
    fixtures_dir: Path = REPO_ROOT / "data" / "fixtures"
    storage_dir: Path = REPO_ROOT / "apps" / "api" / "var"

    rate_limit_enabled: bool = True
    rate_limit_default_per_minute: int = 300
    rate_limit_auth_per_minute: int = 10
    rate_limit_refresh_per_minute: int = 60
    rate_limit_predict_per_minute: int = 120

    batch_inline: bool = True
    batch_max_rows: int = 50_000
    batch_max_bytes: int = 5 * 1024 * 1024
    pii_policy: Literal["reject", "strip"] = "reject"

    llm_provider: Literal["none", "ollama", "gemini", "openai"] = "none"
    llm_timeout_seconds: float = 20.0
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.0-flash"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"

    #: None => seed demo users everywhere except production; set SEED_DEMO_USERS=true to force in production
    seed_demo_users: bool | None = None
    demo_password: SecretStr = SecretStr("MedCostIQ!2026")
    log_level: str = "INFO"
    log_json: bool = True

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            s = v.strip()
            if s.startswith("["):
                import json

                return json.loads(s)
            return [o.strip() for o in s.split(",") if o.strip()]
        return v

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.environment == "production":
            secret = self.jwt_secret.get_secret_value()
            if secret == _DEV_SECRET or len(secret) < 32:
                raise ValueError("JWT_SECRET must be set to a strong (>=32 char) value in production")
            if "*" in self.cors_origins:
                raise ValueError("Wildcard CORS origins are not allowed in production")
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def seed_demo_users_effective(self) -> bool:
        return (not self.is_production) if self.seed_demo_users is None else self.seed_demo_users

    @property
    def uploads_dir(self) -> Path:
        return self.storage_dir / "uploads"

    @property
    def exports_dir(self) -> Path:
        return self.storage_dir / "exports"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
