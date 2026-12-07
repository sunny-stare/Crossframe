"""Database connectivity repository for readiness checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from evalbench.errors import DatabaseUnavailableError

if TYPE_CHECKING:
    from evalbench.db.session import DatabaseManager


class HealthRepository:
    """Executes lightweight SQL connectivity checks against PostgreSQL."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def ping(self) -> None:
        """Verify PostgreSQL connectivity via a trivial SELECT 1 query.

        Raises:
            DatabaseUnavailableError: If the query fails or the database is unreachable.
        """
        try:
            async with self._db.session() as session:
                await session.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError) as exc:
            raise DatabaseUnavailableError("Database readiness check failed.") from exc
