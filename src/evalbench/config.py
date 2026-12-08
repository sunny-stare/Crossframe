"""Application configuration loaded exclusively from environment variables."""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from evalbench.errors import ConfigurationError

_ALLOWED_LOG_LEVELS: Final[frozenset[str]] = frozenset(
    {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
)


class Environment(StrEnum):
    """Runtime deployment environment."""

    LOCAL = "local"
    CI = "ci"
    DEMO = "demo"
    PROD = "prod"


class Settings(BaseSettings):
    """Typed runtime settings validated at application startup."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    database_url: SecretStr = Field(
        ...,
        description="PostgreSQL async SQLAlchemy URL (postgresql+asyncpg://...).",
    )
    log_level: str = Field(default="INFO")
    environment: Environment = Field(default=Environment.LOCAL)
    demo_read_only: bool = Field(default=False)
    evalbench_api_key: SecretStr | None = Field(default=None)
    model_a_base_url: str | None = Field(default=None)
    model_a_api_key: SecretStr | None = Field(default=None)
    model_b_base_url: str | None = Field(default=None)
    model_b_api_key: SecretStr | None = Field(default=None)
    benchmarks_root: Path = Field(default=Path("benchmarks"))
    assets_root: Path = Field(default=Path("data/assets"))

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not raw:
            msg = "DATABASE_URL must not be empty"
            raise ValueError(msg)
        if not raw.startswith("postgresql+asyncpg://"):
            msg = "DATABASE_URL must use the postgresql+asyncpg:// driver scheme"
            raise ValueError(msg)
        return SecretStr(raw)

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in _ALLOWED_LOG_LEVELS:
            allowed = ", ".join(sorted(_ALLOWED_LOG_LEVELS))
            msg = f"LOG_LEVEL must be one of: {allowed}"
            raise ValueError(msg)
        return normalized


def load_settings(*, env_file: Path | str | None = ".env") -> Settings:
    """Load and validate application settings from environment and optional env file.

    Args:
        env_file: Optional dotenv file path; pass None to read process environment only.

    Returns:
        Validated immutable Settings instance.

    Raises:
        ConfigurationError: If required environment variables are missing or invalid.
    """
    try:
        if env_file is None:
            return Settings(_env_file=None)
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        issues = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']).upper()}: {err['msg']}"
            for err in exc.errors()
        )
        raise ConfigurationError(f"Invalid configuration: {issues}") from exc


def resolve_env_secret(env_var_name: str) -> str | None:
    """Read an optional runtime secret by env var name (only config.py reads os.environ)."""
    value = os.environ.get(env_var_name)
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None
