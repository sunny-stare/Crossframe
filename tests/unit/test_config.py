"""Unit tests for environment configuration loading and validation."""

from __future__ import annotations

import pytest

from evalbench.config import Environment, load_settings
from evalbench.errors import ConfigurationError


def test_load_settings_missing_database_url_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ConfigurationError, match="DATABASE_URL"):
        load_settings(env_file=None)


def test_load_settings_valid_env_masks_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://app:supersecret@db:5432/app")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("ENVIRONMENT", "ci")
    monkeypatch.setenv("EVALBENCH_API_KEY", "top-secret-key")

    settings = load_settings(env_file=None)

    assert settings.log_level == "DEBUG"
    assert settings.environment is Environment.CI
    assert "supersecret" not in repr(settings)
    assert "top-secret-key" not in repr(settings)


def test_load_settings_rejects_invalid_driver_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite:///local.db")
    with pytest.raises(ConfigurationError, match="postgresql\\+asyncpg://"):
        load_settings(env_file=None)


def test_load_settings_rejects_empty_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "   ")
    with pytest.raises(ConfigurationError, match="DATABASE_URL"):
        load_settings(env_file=None)


def test_load_settings_rejects_invalid_log_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://app:app@db:5432/app")
    monkeypatch.setenv("LOG_LEVEL", "VERBOSE")
    with pytest.raises(ConfigurationError, match="LOG_LEVEL"):
        load_settings(env_file=None)
