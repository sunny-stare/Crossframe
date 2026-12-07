"""Recursive secret redaction for persisted payloads and raw provider responses."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from pydantic import JsonValue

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
        "access_token",
        "refresh_token",
    }
)
_TOKEN_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?i)\b(bearer\s+|sk-|hf_)[A-Za-z0-9._\-]+")


def redact_json_value(value: JsonValue) -> JsonValue:
    """Scrub secret keys and token patterns recursively from JSON payloads."""
    if isinstance(value, str):
        return _TOKEN_PATTERN.sub(_REDACTED, value)
    if isinstance(value, list):
        return [redact_json_value(item) for item in value]
    if isinstance(value, dict):
        return {
            key: (_REDACTED if key.lower() in _SENSITIVE_KEYS else redact_json_value(item))
            for key, item in value.items()
        }
    return value


def redact_json_dict(payload: dict[str, JsonValue] | None) -> dict[str, JsonValue] | None:
    """Scrub secret keys and token patterns from an optional JSON object."""
    if payload is None:
        return None
    cleaned = redact_json_value(payload)
    if isinstance(cleaned, dict):
        return cleaned
    return None
