"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from evalbench import __version__
from evalbench.api.errors import PROBLEM_MEDIA_TYPE, register_exception_handlers
from evalbench.api.v1 import router as v1_router
from evalbench.clock import UtcClock
from evalbench.config import Settings, load_settings, resolve_env_secret
from evalbench.db.session import DatabaseManager
from evalbench.logging import configure_logging, get_logger
from evalbench.repositories.run_repo import RunRepository
from evalbench.schemas.common import ProblemDetail
from evalbench.services.run_service import RunService
from evalbench.storage.assets import LocalAssetStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

_MUTATING_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _install_request_middleware(app: FastAPI, settings: Settings) -> None:
    @app.middleware("http")
    async def _request_context_and_demo_guard(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )
        try:
            if settings.demo_read_only and request.method in _MUTATING_METHODS:
                problem = ProblemDetail(
                    type="https://evalbench.local/errors/demo_read_only",
                    title="Demo read-only mode",
                    status=403,
                    detail="Mutations are disabled while DEMO_READ_ONLY=true.",
                    instance=request.url.path,
                )
                resp: Response = JSONResponse(
                    status_code=403,
                    content=problem.model_dump(exclude_none=True),
                    media_type=PROBLEM_MEDIA_TYPE,
                )
            else:
                resp = await call_next(request)
            resp.headers["X-Request-ID"] = request_id
            return resp
        finally:
            structlog.contextvars.clear_contextvars()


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
        run_service = RunService(
            repo=RunRepository(db),
            asset_store=LocalAssetStore(resolved_settings.assets_root),
            clock=UtcClock(),
            secret_resolver=resolve_env_secret,
        )
        app.state.settings = resolved_settings
        app.state.db = db
        app.state.run_service = run_service
        logger.info("api_started", environment=resolved_settings.environment.value)
        try:
            yield
        finally:
            await run_service.shutdown()
            await db.dispose()
            logger.info("api_stopped")

    app = FastAPI(
        title="Multimodal Evaluation Workbench",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    register_exception_handlers(app)
    _install_request_middleware(app, resolved_settings)
    app.include_router(v1_router)
    return app
