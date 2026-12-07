"""Health check business logic."""

from __future__ import annotations

from typing import Protocol

from evalbench.schemas.common import HealthResponse


class DatabaseProbe(Protocol):
    """Port for verifying backing database availability."""

    async def ping(self) -> None:
        """Raise DatabaseUnavailableError if the database is unreachable."""


class HealthService:
    """Computes liveness and readiness status payloads."""

    def __init__(self, version: str, probe: DatabaseProbe) -> None:
        self._version = version
        self._probe = probe

    async def check_live(self) -> HealthResponse:
        """Return process liveness without hitting external dependencies."""
        return HealthResponse(
            status="ok",
            version=self._version,
            database="not_checked",
        )

    async def check_ready(self) -> HealthResponse:
        """Verify backing database connectivity and return readiness status."""
        await self._probe.ping()
        return HealthResponse(
            status="ok",
            version=self._version,
            database="ok",
        )
