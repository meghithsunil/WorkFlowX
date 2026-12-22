"""Environment-backed application settings."""

from functools import lru_cache
import os
from pathlib import Path

from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


_ENV_FILE = (
    None
    if os.environ.get("WORKFLOWX_DISABLE_DOTENV", "").strip().casefold()
    in {"1", "true", "yes"}
    else Path(__file__).resolve().parents[2] / ".env"
)


class Settings(BaseSettings):
    """Runtime settings loaded from environment and backend/.env."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "WorkFlowX API"
    app_version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False
    dev_expose_invitation_token: bool = False
    dev_allow_self_email_verification: bool = False
    database_url: SecretStr = Field(
        default=SecretStr(
            "mysql+pymysql://localhost:3306/workflowx_db?charset=utf8mb4"
        ),
        description="SQLAlchemy MySQL URL; configure DATABASE_URL in backend/.env.",
    )
    jwt_secret_key: SecretStr = Field(
        default=SecretStr(""),
        description="HMAC signing key; configure JWT_SECRET_KEY in backend/.env.",
    )
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_issuer: str = "workflowx-api"
    access_token_expire_minutes: int = Field(default=15, gt=0, le=1440)
    auth_register_rate_limit: str = "5/minute"
    auth_login_rate_limit: str = "10/minute"
    rate_limit_storage_uri: SecretStr | None = None
    attachment_storage_root: Path = Field(
        default=Path(__file__).resolve().parents[2] / "var" / "private" / "attachments"
    )
    attachment_max_size_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    attachment_scanner_backend: Literal["disabled", "clamav"] = "disabled"
    attachment_clamav_host: str | None = None
    attachment_clamav_port: int = Field(default=3310, ge=1, le=65535)
    attachment_scanner_timeout_seconds: float = Field(default=15.0, gt=0, le=120)

    @field_validator("attachment_storage_root")
    @classmethod
    def resolve_attachment_storage_root(cls, value: Path) -> Path:
        if not value.is_absolute():
            value = Path(__file__).resolve().parents[2] / value
        return value.expanduser().resolve()

    @model_validator(mode="after")
    def validate_attachment_scanner_settings(self) -> "Settings":
        if self.attachment_scanner_backend == "clamav" and not self.attachment_clamav_host:
            raise ValueError(
                "ATTACHMENT_CLAMAV_HOST is required when ATTACHMENT_SCANNER_BACKEND=clamav."
            )
        return self

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        """Fail fast in production when critical secrets or DB URL are missing/weak."""
        if self.environment.strip().casefold() != "production":
            return self
        if "database_url" not in self.model_fields_set or not self.database_url.get_secret_value().strip():
            raise ValueError(
                "DATABASE_URL must be explicitly configured when ENVIRONMENT=production."
            )
        jwt_key = self.jwt_secret_key.get_secret_value()
        if len(jwt_key.encode("utf-8")) < 32:
            raise ValueError(
                "JWT_SECRET_KEY must contain at least 32 bytes when ENVIRONMENT=production."
            )
        return self

    @property
    def debug_enabled(self) -> bool:
        """Allow traceback responses only in explicitly local environments."""
        local_environments = {"development", "dev", "local"}
        return self.debug and self.environment.strip().casefold() in local_environments

    @property
    def can_expose_dev_invitation_token(self) -> bool:
        """Expose raw invitation tokens only with explicit opt-in in local debug mode."""
        return self.debug_enabled and self.dev_expose_invitation_token

    @property
    def can_dev_self_verify_email(self) -> bool:
        """Allow self-service dev email verification only with explicit opt-in in local debug mode."""
        return self.debug_enabled and self.dev_allow_self_email_verification

    @property
    def uses_local_rate_limit_storage(self) -> bool:
        """Whether process-local rate limit counters are acceptable here."""
        return self.environment.strip().casefold() in {
            "development",
            "dev",
            "local",
            "test",
            "testing",
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings so the application uses one configuration snapshot."""
    return Settings()


settings = get_settings()
