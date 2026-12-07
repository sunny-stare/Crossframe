"""Unit tests for structured logging and secret redaction."""

from __future__ import annotations

import logging

from evalbench.logging import _REDACTED, configure_logging, redact_sensitive_fields


def test_redact_sensitive_fields_scrubs_keys_and_bearer_tokens() -> None:
    event = {
        "event": "outbound_call",
        "authorization": "Bearer sk-1234567890",
        "headers": {
            "X-API-Key": "my-secret",
            "Content-Type": "application/json",
        },
        "nested": [{"token": "abc"}, "Authorization: Bearer tok_xyz_999"],
        "safe": "ok",
    }

    sanitized = redact_sensitive_fields(logging.getLogger("test"), "info", event)

    assert sanitized["authorization"] == _REDACTED
    headers = sanitized["headers"]
    assert isinstance(headers, dict)
    assert headers["X-API-Key"] == _REDACTED
    assert headers["Content-Type"] == "application/json"
    nested = sanitized["nested"]
    assert isinstance(nested, list)
    assert nested[0] == {"token": _REDACTED}
    assert isinstance(nested[1], str)
    assert "tok_xyz_999" not in nested[1]
    assert sanitized["safe"] == "ok"


def test_configure_logging_accepts_standard_level() -> None:
    configure_logging("INFO")
    assert logging.getLogger().level == logging.INFO
