"""Structured JSON logging with sensitive-field redaction."""

from __future__ import annotations

import logging
import re
from typing import Final

import structlog

_REDACTED: Final[str] = "[REDACTED]"
_SENSITIVE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "authorization",
        "x-api-key",
        "api_key",
        "apikey",
        "password",
        "secret",
        "token",
        "database_url",
        "model_a_api_key",
        "model_b_api_key",
        "evalbench_api_key",
    }
)
_BEARER_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?i)\b(bearer\s+|sk-|hf_)[A-Za-z0-9._\-]+")


def _redact_value(value: object) -> object:
    if isinstance(value, str):
        return _BEARER_PATTERN.sub(_REDACTED, value)
    if isinstance(value, dict):
        return {
            str(k): (_REDACTED if str(k).lower() in _SENSITIVE_KEYS else _redact_value(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    return value


def redact_sensitive_fields(
    _logger: structlog.types.WrappedLogger,
    _method_name: str,
    event_dict: structlog.types.EventDict,
) -> structlog.types.EventDict:
    """Scrub secret keys and bearer/API token patterns from structured log events."""
    sanitized: structlog.types.EventDict = {}
    for key, value in event_dict.items():
        if key.lower() in _SENSITIVE_KEYS:
            sanitized[key] = _REDACTED
        else:
            sanitized[key] = _redact_value(value)
    return sanitized


def configure_logging(log_level: str) -> None:
    """Configure stdlib logging and structlog JSON output.

    Args:
        log_level: Standard logging level name (e.g., INFO, DEBUG).
    """
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(format="%(message)s", level=level, force=True)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            redact_sensitive_fields,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a bound structlog logger for the given module or component name."""
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
