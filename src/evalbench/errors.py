"""Domain exceptions mapped cleanly to HTTP RFC 9457 problem responses."""

from __future__ import annotations


class EvalBenchError(Exception):
    """Base domain exception carrying HTTP problem metadata."""

    code: str = "internal_error"
    title: str = "Application error"
    status_code: int = 500

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ConfigurationError(EvalBenchError):
    """Raised when required environment configuration is missing or invalid."""

    code = "configuration_error"
    title = "Invalid configuration"
    status_code = 500


class NotFoundError(EvalBenchError):
    """Raised when a requested domain resource does not exist."""

    code = "not_found"
    title = "Resource not found"
    status_code = 404


class ConflictError(EvalBenchError):
    """Raised when an operation violates resource state or uniqueness."""

    code = "conflict"
    title = "Resource conflict"
    status_code = 409


class ValidationDomainError(EvalBenchError):
    """Raised when domain-level invariants fail."""

    code = "validation_error"
    title = "Validation failed"
    status_code = 422


class DatabaseUnavailableError(EvalBenchError):
    """Raised when the backing PostgreSQL database cannot be reached."""

    code = "database_unavailable"
    title = "Database unavailable"
    status_code = 503


class UnauthorizedError(EvalBenchError):
    """Raised when write-endpoint authentication fails."""

    code = "unauthorized"
    title = "Unauthorized"
    status_code = 401


class ForbiddenError(EvalBenchError):
    """Raised when an operation is blocked by server policy (e.g. DEMO_READ_ONLY)."""

    code = "forbidden"
    title = "Forbidden"
    status_code = 403
