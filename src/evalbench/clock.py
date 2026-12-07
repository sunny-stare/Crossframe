"""Injectable clock abstraction for deterministic time handling."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """Port returning the current UTC timestamp."""

    def now(self) -> datetime:
        """Return current timezone-aware UTC datetime."""


class UtcClock:
    """Production clock returning real UTC timestamps."""

    def now(self) -> datetime:
        """Return current UTC datetime."""
        return datetime.now(UTC)
