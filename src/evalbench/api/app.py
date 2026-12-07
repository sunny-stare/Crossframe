"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI

from evalbench import __version__
from evalbench.api.errors import register_exception_handlers
from evalbench.api.v1 import router as v1_router
from evalbench.config import Settings, load_settings
from evalbench.db.session import DatabaseManager
from evalbench.logging import configure_logging, get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance.

    Args:
        settings: Optional pre-loaded Settings (defaults to loading from env).

    Returns:
        Configured FastAPI app with lifespan-managed DB pool and v1 routes.
    """
    resolved_settings = settings if settings is not None else load_settings()
    configure_logging(resolved_settings.log_level)
    logger = get_logger(__name__)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = DatabaseManager(resolved_settings.database_url.get_secret_value())
        app.state.settings = resolved_settings
        app.state.db = db
        logger.info("api_started", environment=resolved_settings.environment.value)
        try:
            yield
        finally:
            await db.dispose()
            logger.info("api_stopped")

    app = FastAPI(
        title="Multimodal Evaluation Workbench",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    register_exception_handlers(app)
    app.include_router(v1_router)
    return app
