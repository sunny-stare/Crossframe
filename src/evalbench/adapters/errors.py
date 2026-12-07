"""Typed adapter exceptions separating retryable and non-retryable failures."""

from __future__ import annotations


class AdapterError(Exception):
    """Base error raised by model adapters."""

    retryable: bool = False

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class AdapterTimeout(AdapterError):
    """Raised when an outbound model call exceeds its configured timeout."""

    retryable = True


class AdapterRateLimited(AdapterError):
    """Raised when a model provider returns HTTP 429 rate limiting."""

    retryable = True


class AdapterUnavailable(AdapterError):
    """Raised when a model provider fails with 5xx or transport errors."""

    retryable = True


class AdapterBadRequest(AdapterError):
    """Raised when a provider rejects the request payload or credentials (4xx != 429)."""

    retryable = False
