"""FastAPI dependency providers resolved from application state."""

from fastapi import Request

from evalbench import __version__
from evalbench.db.session import DatabaseManager
from evalbench.repositories.health import HealthRepository
from evalbench.services.health import HealthService


def get_database_manager(request: Request) -> DatabaseManager:
    """Return the DatabaseManager stored on FastAPI application state."""
    db: DatabaseManager = request.app.state.db
    return db


def get_health_service(request: Request) -> HealthService:
    """Build a request-scoped HealthService with injected repository."""
    db = get_database_manager(request)
    return HealthService(version=__version__, probe=HealthRepository(db))
