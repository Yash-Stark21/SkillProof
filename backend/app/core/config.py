"""Environment-backed application settings."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration loaded from process environment or ``backend/.env``."""

    database_url: str = Field(
        default="postgresql+psycopg://skillproof:skillproof@localhost:5432/skillproof",
        validation_alias="DATABASE_URL",
    )
    test_database_url: str | None = Field(default=None, validation_alias="TEST_DATABASE_URL")
    mcp_context_imports_enabled: bool = Field(
        default=False,
        validation_alias="MCP_CONTEXT_IMPORTS_ENABLED",
    )
    mcp_context_sources_json: str = Field(
        default="[]",
        validation_alias="MCP_CONTEXT_SOURCES_JSON",
    )
    auth_jwt_secret: str = Field(
        default="",
        validation_alias="AUTH_JWT_SECRET",
    )
    auth_jwt_issuer: str = Field(
        default="skillproof",
        validation_alias="AUTH_JWT_ISSUER",
    )
    auth_jwt_audience: str = Field(
        default="skillproof-api",
        validation_alias="AUTH_JWT_AUDIENCE",
    )
    auth_access_token_ttl_seconds: int = Field(
        default=900,
        ge=60,
        le=3600,
        validation_alias="AUTH_ACCESS_TOKEN_TTL_SECONDS",
    )
    auth_refresh_token_ttl_seconds: int = Field(
        default=604_800,
        ge=300,
        le=2_592_000,
        validation_alias="AUTH_REFRESH_TOKEN_TTL_SECONDS",
    )
    auth_rate_limit_enabled: bool = Field(
        default=True,
        validation_alias="AUTH_RATE_LIMIT_ENABLED",
    )
    auth_rate_limit_max_attempts: int = Field(
        default=10,
        ge=1,
        le=1000,
        validation_alias="AUTH_RATE_LIMIT_MAX_ATTEMPTS",
    )
    auth_rate_limit_window_seconds: int = Field(
        default=60,
        ge=1,
        le=3600,
        validation_alias="AUTH_RATE_LIMIT_WINDOW_SECONDS",
    )

    model_config = SettingsConfigDict(
        env_file=_BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one immutable-by-convention settings snapshot per process."""

    return Settings()
