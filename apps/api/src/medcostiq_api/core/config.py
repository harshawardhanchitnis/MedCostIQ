"""Strict environment-driven configuration (pydantic-settings).

Secure by default: outside ``development``/``test`` the API refuses to start with the built-in or a weak JWT secret,
insecure cookies, an in-memory Redis, or demo accounts that use the public demo password.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[5]
_DEV_SECRET = "dev-only-insecure-secret-change-me-please-0123456789"  # noqa: S105 - refused outside dev/test
DEFAULT_DEMO_PASSWORD = "MedCostIQ!2026"  # noqa: S105 - public (README); refused outside dev/test
LOCAL_ENVIRONMENTS = ("development", "test")
_AUTO = ("", "auto", "none", "null")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False)

    environment: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "MedCostIQ API"
    api_prefix: str = "/api/v1"

    database_url: str = "sqlite+aiosqlite:///./var/medcostiq.db"
    redis_url: str = "redis://localhost:6379/0"
    redis_required: bool = False

    #: Empty => the built-in development secret (accepted only in development/test).
    jwt_secret: SecretStr = SecretStr(_DEV_SECRET)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "medcostiq"
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=7, ge=1, le=60)
    refresh_cookie_name: str = "mciq_refresh"
    # A just-rotated refresh token replayed within this window while its family still has a live token is a
    # benign concurrent refresh (two tabs / parallel requests), not theft (Auth0-style "reuse interval").
    refresh_reuse_grace_seconds: int = Field(default=15, ge=0, le=120)
    #: None/"" => Secure cookies everywhere except development/test; False is refused outside development/test.
    cookie_secure: bool | None = None
    #: Non-HttpOnly cookie (value "1", no secret) telling the web app a refresh cookie exists, so anonymous visitors
    #: are not sent through a refresh round trip on every page load.
    session_hint_cookie_name: str = "mciq_session"

    # NoDecode: accept a plain comma-separated env value (CORS_ORIGINS=http://a,http://b) as well as JSON
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    #: Number of reverse proxies in front of the API that each append their peer's address to X-Forwarded-For.
    #: 0 => always use the socket peer. N => use the N-th entry from the right (the address the outermost trusted
    #: proxy saw). Entries further left are client-controlled and never used.
    trusted_proxy_count: int = Field(default=0, ge=0, le=5)
    #: Optional allowlist (IPs/CIDRs) for the socket peer; when set, X-Forwarded-For from any other peer is ignored.
    trusted_proxies: Annotated[list[str], NoDecode] = []
    #: Bearer token Prometheus must send to GET /metrics. Unset => open in development/test, closed elsewhere.
    metrics_token: SecretStr | None = None

    artifacts_dir: Path = REPO_ROOT / "ml" / "artifacts"
    fixtures_dir: Path = REPO_ROOT / "data" / "fixtures"
    storage_dir: Path = REPO_ROOT / "apps" / "api" / "var"

    rate_limit_enabled: bool = True
    rate_limit_default_per_minute: int = 300
    rate_limit_auth_per_minute: int = 10
    rate_limit_refresh_per_minute: int = 60
    rate_limit_predict_per_minute: int = 120
    #: Failed logins allowed per 15 minutes for one (normalised) account from one source: one client address, or one
    #: browser that has signed in to the account before (device cookie). Successes are not counted.
    rate_limit_login_failures_per_account: int = 10
    #: Failed logins allowed per account per 15 minutes from all browsers *without* that account's device cookie
    #: together (stops guessing spread over many addresses). Browsers that signed in before are never blocked by it,
    #: so a stranger cannot lock the owner out.
    rate_limit_login_failures_per_account_total: int = 100
    #: HttpOnly cookie marking a browser that has signed in to an account before (account-bound HMAC, no secret).
    login_device_cookie_name: str = "mciq_device"
    login_device_cookie_days: int = Field(default=180, ge=1, le=400)
    #: Revoked/expired refresh tokens are purged on this interval (0 disables the background purge).
    refresh_token_purge_interval_hours: int = Field(default=24, ge=0)

    batch_inline: bool = True
    batch_max_rows: int = 50_000
    batch_max_bytes: int = 5 * 1024 * 1024
    pii_policy: Literal["reject", "strip"] = "reject"
    batch_retention_days: int = Field(default=7, ge=1)
    batch_stale_after_minutes: int = Field(default=120, ge=1)
    batch_sse_max_seconds: int = Field(default=120, ge=5)
    batch_sse_max_streams_per_user: int = Field(default=4, ge=1)

    llm_provider: Literal["none", "ollama", "gemini", "openai"] = "none"
    llm_timeout_seconds: float = 20.0
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.0-flash"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"

    #: None/""/"auto" => seed demo users only in development/test. Elsewhere SEED_DEMO_USERS=true also needs a
    #: private DEMO_PASSWORD (the default one is published in the README).
    seed_demo_users: bool | None = None
    demo_password: SecretStr = SecretStr(DEFAULT_DEMO_PASSWORD)
    log_level: str = "INFO"
    log_json: bool = True

    @field_validator("seed_demo_users", "cookie_secure", mode="before")
    @classmethod
    def _auto_bool(cls, v: object) -> object:
        return None if isinstance(v, str) and v.strip().lower() in _AUTO else v

    @field_validator("jwt_secret", mode="before")
    @classmethod
    def _empty_secret_is_unset(cls, v: object) -> object:
        raw = v.get_secret_value() if isinstance(v, SecretStr) else v
        return _DEV_SECRET if isinstance(raw, str) and not raw.strip() else v

    @field_validator("cors_origins", "trusted_proxies", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            s = v.strip()
            if s.startswith("["):
                import json

                return json.loads(s)
            return [o.strip() for o in s.split(",") if o.strip()]
        return v

    @field_validator("trusted_proxies")
    @classmethod
    def _valid_networks(cls, v: list[str]) -> list[str]:
        import ipaddress

        for net in v:
            ipaddress.ip_network(net, strict=False)  # raises ValueError on garbage
        return v

    @model_validator(mode="after")
    def _deployment_guards(self) -> Settings:
        if self.is_local:
            return self
        env = self.environment
        secret = self.jwt_secret.get_secret_value()
        if secret == _DEV_SECRET or len(secret) < 32 or len(set(secret)) < 16:
            raise ValueError(f"JWT_SECRET must be set to a strong random value (>= 32 chars, >= 16 distinct) when "
                             f"ENVIRONMENT={env}; generate one with: "
                             "python -c 'import secrets; print(secrets.token_urlsafe(48))'")
        if self.cookie_secure is False:
            raise ValueError(f"COOKIE_SECURE=false is only allowed in development/test (ENVIRONMENT={env})")
        if self.seed_demo_users:
            demo = self.demo_password.get_secret_value()
            if demo == DEFAULT_DEMO_PASSWORD or len(demo) < 12:
                raise ValueError(f"SEED_DEMO_USERS=true with ENVIRONMENT={env} needs a private DEMO_PASSWORD "
                                 "(>= 12 chars, not the published default)")
        if self.redis_url.startswith("memory://"):
            raise ValueError(f"REDIS_URL=memory:// is only allowed in development/test (ENVIRONMENT={env})")
        if "*" in self.cors_origins:
            raise ValueError(f"Wildcard CORS origins are not allowed (ENVIRONMENT={env})")
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_local(self) -> bool:
        """development or test: the only environments where dev secrets, demo users and memory Redis are allowed."""
        return self.environment in LOCAL_ENVIRONMENTS

    @property
    def seed_demo_users_effective(self) -> bool:
        return self.is_local if self.seed_demo_users is None else self.seed_demo_users

    @property
    def demo_accounts_public(self) -> bool:
        """Whether the sign-in page may list the demo accounts and their password (development/test only)."""
        return self.is_local and self.seed_demo_users_effective

    @property
    def secure_cookies(self) -> bool:
        return (not self.is_local) if self.cookie_secure is None else self.cookie_secure

    @property
    def redis_required_effective(self) -> bool:
        return self.redis_required or not self.is_local

    @property
    def uploads_dir(self) -> Path:
        return self.storage_dir / "uploads"

    @property
    def exports_dir(self) -> Path:
        return self.storage_dir / "exports"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
